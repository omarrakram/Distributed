"""Autoscaling controller: the single owner of worker capacity.

Each interval (leader only):
  MEASURE  queue + worker metrics from PostgreSQL, live processes from the agents
  DECIDE   ``policy.decide`` (thresholds, sustain windows, cooldown, min/max)
  ACT      reconcile actual → desired: start real workers via an agent, or drain an
           idle worker through the broker and stop it gracefully via its agent
  WAIT     sleep ``interval_seconds``
Every decision and its reason is persisted in ``scaling_decisions``.
Crashed workers are replaced (``replace``) so capacity follows the desired count.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from pathlib import Path
from typing import Any

import asyncpg
import httpx

from dtq.agent.client import AgentClient, AgentInventory
from dtq.autoscaler import store
from dtq.autoscaler.policy import Decision, Metrics, PolicyState, ScalingConfig, clamp, decide
from dtq.broker.leadership import LeaderElection
from dtq.common.config import AutoscalerSettings
from dtq.db import events_repo
from dtq.db.migrate import wait_for_schema
from dtq.db.pool import create_pool

log = logging.getLogger("dtq.autoscaler")


class Controller:
    def __init__(self, pool: asyncpg.Pool, s: AutoscalerSettings, agents: AgentClient,
                 broker: httpx.AsyncClient) -> None:
        self.pool = pool
        self.s = s
        self.agents = agents
        self.broker = broker
        self.last_sample = 0.0
        self.initialised = False
        self.last_hold_reason: str | None = None
        self.prev_actual: int | None = None

    # ------------------------------------------------------------------ cycle
    async def cycle(self, cfg: ScalingConfig) -> Decision | None:
        now = time.time()
        invs = await self.agents.inventories()
        down = [i for i in invs if not i.ok]
        metrics, totals = await store.collect_metrics(self.pool)
        state = await store.load_state(self.pool)
        counted = [(inv, w) for inv in invs if inv.ok for w in inv.live if w["state"] != "stopping"]
        metrics.managed = len(counted)

        if not self.initialised:
            self.initialised = True
            if not state["desired_workers"] and not state["heartbeat_at"]:
                state["desired_workers"] = (max(cfg.min_workers, self.s.initial_workers)
                                            if cfg.mode == "auto" else cfg.manual_target)
        pstate = PolicyState(desired=state["desired_workers"], pressure_since=state["pressure_ts"],
                             idle_since=state["idle_ts"], last_scale_at=state["last_scale_ts"])
        if down:
            reason = "agent unreachable: " + ", ".join(f"{i.url} ({i.error})" for i in down)
            if reason != self.last_hold_reason:
                self.last_hold_reason = reason
                log.warning(reason)
                await store.record_decision(self.pool, mode=cfg.mode, action="hold", from_workers=len(counted),
                                            to_workers=pstate.desired, reason=reason, outcome="suppressed")
            await self._save(pstate.desired, len(counted), pstate, f"holding: {reason}", metrics)
            return None

        await self._process_commands(cfg, invs)
        cfg = await store.load_config(self.pool)  # commands may have changed the manual target

        decision = decide(cfg, pstate, metrics, now)
        if cfg.mode == "auto":
            clamped = clamp(pstate.desired, cfg.min_workers, cfg.max_workers)
            if decision.action == "hold" and clamped != pstate.desired:
                decision.desired = clamped
                decision.action = "reconcile"
                decision.reason = f"desired {pstate.desired} outside [{cfg.min_workers}, {cfg.max_workers}] → {clamped}"
        if decision.action in ("scale_up", "scale_down", "manual_target", "reconcile"):
            await store.record_decision(self.pool, mode=cfg.mode, action=decision.action,
                                        from_workers=pstate.desired, to_workers=decision.desired,
                                        reason=decision.reason, metrics=metrics.as_dict() | decision.detail)
            await events_repo.emit(self.pool, "INFO", "autoscaler", f"scale.{decision.action}",
                                   f"Autoscaler {decision.action.replace('_', ' ')}: {decision.reason}",
                                   details={"from": pstate.desired, "to": decision.desired})
            log.info("decision %s: %s", decision.action, decision.reason)
        last_scale_at = now if decision.scaled else pstate.last_scale_at
        pstate = PolicyState(decision.desired, decision.pressure_since, decision.idle_since, last_scale_at)

        await self._reconcile(cfg, decision, invs, counted, metrics)
        self.prev_actual = len(counted)
        await self._save(decision.desired, len(counted), pstate, decision.reason, metrics)
        if now - self.last_sample >= self.s.metrics_sample_interval_s:
            self.last_sample = now
            await store.insert_sample(self.pool, metrics, totals, decision.desired)
        return decision

    async def _save(self, desired: int, actual: int, p: PolicyState, reason: str, m: Metrics) -> None:
        await store.save_state(self.pool, desired=desired, actual=actual, leader_id=self.s.instance_id,
                               pressure_since=p.pressure_since, idle_since=p.idle_since,
                               last_scale_at=p.last_scale_at, last_decision=reason, last_metrics=m.as_dict())

    # -------------------------------------------------------------- reconcile
    async def _reconcile(self, cfg: ScalingConfig, d: Decision, invs: list[AgentInventory],
                         counted: list[tuple[AgentInventory, dict]], m: Metrics) -> None:
        actual, desired = len(counted), d.desired
        if actual < desired:
            n = min(desired - actual, self.s.max_starts_per_cycle)
            target = max((i for i in invs if i.ok), key=lambda i: i.free_capacity, default=None)
            if target is None or target.free_capacity == 0:
                log.warning("no agent has free capacity to start workers")
                return
            n = min(n, target.free_capacity)
            if d.action not in ("scale_up", "manual_target", "reconcile"):
                # Capacity was complete in the previous cycle and is not now → a worker died.
                crashed = self.prev_actual is not None and self.prev_actual >= desired
                action = "replace" if crashed else "reconcile"
                reason = (f"actual {actual} < desired {desired} (a worker exited or crashed): "
                          f"starting {n} replacement(s)" if crashed
                          else f"bringing capacity up to desired {desired} (actual {actual}): starting {n} worker(s)")
                await store.record_decision(self.pool, mode=cfg.mode, action=action, from_workers=actual,
                                            to_workers=actual + n, reason=reason, metrics=m.as_dict())
                await events_repo.emit(self.pool, "WARNING" if crashed else "INFO", "autoscaler",
                                       f"scale.{action}", reason)
            try:
                started = await self.agents.start(target.url, n, cfg.worker_capacity)
                names = ", ".join(w["name"] for w in started)
                await events_repo.emit(self.pool, "INFO", "autoscaler", "scale.workers_started",
                                       f"Started {len(started)} worker process(es) via agent {target.agent_id}: {names}",
                                       details={"agent": target.agent_id, "workers": [w["name"] for w in started]})
            except Exception as exc:  # noqa: BLE001
                log.error("starting workers failed: %s", exc)
                await store.record_decision(self.pool, mode=cfg.mode, action="reconcile", from_workers=actual,
                                            to_workers=desired, reason="start workers", outcome="failed",
                                            error=str(exc)[:500])
        elif actual > desired:
            victims = await self._pick_victims(actual - desired, cfg, counted)
            for inv, w, row in victims:
                await self._drain_and_stop(cfg, inv, w["name"], row, "autoscaler scale-down")

    async def _pick_victims(self, excess: int, cfg: ScalingConfig,
                            counted: list[tuple[AgentInventory, dict]]) -> list[tuple]:
        rows = await store.live_workers(self.pool)
        by_key: dict[tuple, dict] = {}
        for r in rows:  # newest incarnation first
            by_key.setdefault((r["agent_id"], r["name"]), r)
        ranked = []
        for inv, w in counted:
            row = by_key.get((inv.agent_id, w["name"]))
            if row is None:
                ranked.append(((0, 0.0), inv, w, None))  # not registered yet: cheapest to stop
            elif row["active"] == 0 and row["status"] != "DRAINING":
                last = row["last_assigned_at"].timestamp() if row["last_assigned_at"] else 0.0
                ranked.append(((1, last), inv, w, row))  # idle: least recently used first
            elif cfg.mode == "manual":
                ranked.append(((2 + row["active"], 0.0), inv, w, row))  # busy: drained gracefully
        ranked.sort(key=lambda x: x[0])
        return [(inv, w, row) for _, inv, w, row in ranked[:excess]]

    async def _drain_and_stop(self, cfg: ScalingConfig, inv: AgentInventory, name: str,
                              row: dict | None, reason: str) -> None:
        if row is not None:
            try:
                await self.broker.post(f"/v1/workers/{row['id']}/drain", json={"reason": reason})
            except httpx.HTTPError as exc:
                log.warning("broker drain of %s failed: %s", name, exc)
        try:
            await self.agents.stop(inv.url, name, cfg.graceful_timeout_seconds)
            await events_repo.emit(self.pool, "INFO", "autoscaler", "scale.worker_stopping",
                                   f"Gracefully stopping {name} ({reason}; timeout {cfg.graceful_timeout_seconds:.0f}s)",
                                   worker_id=row["id"] if row else None)
        except Exception as exc:  # noqa: BLE001
            log.error("stopping %s failed: %s", name, exc)

    # --------------------------------------------------------------- commands
    async def _process_commands(self, cfg: ScalingConfig, invs: list[AgentInventory]) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                commands = await store.claim_commands(conn)
                for cmd in commands:
                    ok, result = await self._execute_command(conn, cfg, invs, cmd)
                    await store.finish_command(conn, cmd["id"], ok, result)

    async def _execute_command(self, conn, cfg: ScalingConfig, invs: list[AgentInventory],
                               cmd: dict) -> tuple[bool, dict[str, Any]]:
        if cmd["command"] != "drain_worker":
            return False, {"error": f"unknown command {cmd['command']}"}
        worker_id = cmd["args"].get("worker_id")
        row = await conn.fetchrow(
            "SELECT id, name, agent_id, status FROM workers WHERE id = $1::uuid", worker_id
        )
        if row is None or row["status"] not in ("ACTIVE", "SUSPECT", "DRAINING"):
            return False, {"error": "worker is not live"}
        inv = next((i for i in invs if i.ok and i.agent_id == row["agent_id"]
                    and any(w["name"] == row["name"] for w in i.workers)), None)
        if inv is not None:
            await self._drain_and_stop(cfg, inv, row["name"], dict(row), "operator request")
        else:  # unmanaged worker (e.g. started by hand on another host): drain via the protocol only
            await self.broker.post(f"/v1/workers/{row['id']}/drain", json={"reason": "operator request"})
        note = "managed by agent" if inv else "unmanaged: drained via broker protocol"
        if cfg.mode == "manual" and inv is not None:
            new_target = max(0, cfg.manual_target - 1)
            await conn.execute("UPDATE autoscaler_config SET manual_target = $1, updated_at = now(), "
                               "updated_by = 'drain command' WHERE id = 1", new_target)
            note += f"; manual target {cfg.manual_target}→{new_target}"
        await store.record_decision(conn, mode=cfg.mode, action="drain_worker", from_workers=cfg.manual_target,
                                    to_workers=cfg.manual_target - (1 if cfg.mode == "manual" and inv else 0),
                                    reason=f"operator drained {row['name']} ({note})")
        return True, {"worker": row["name"], "note": note}


async def run_forever(s: AutoscalerSettings, alive_file: str | None = None) -> None:
    pool = await create_pool(s.database_url, s.db_pool_min, s.db_pool_max)
    await wait_for_schema(pool)
    agents = AgentClient(s.agent_url_list, s.agent_token.get_secret_value(), s.request_timeout_s)
    broker = httpx.AsyncClient(base_url=s.broker_url, timeout=s.request_timeout_s,
                               headers={"X-Cluster-Token": s.cluster_token.get_secret_value()})
    leader = LeaderElection(s.database_url, "dtq.autoscaler")
    leader_task = asyncio.create_task(leader.run())
    controller = Controller(pool, s, agents, broker)
    await events_repo.emit(pool, "INFO", "autoscaler", "autoscaler.started",
                           f"Autoscaler {s.instance_id} started (agents: {', '.join(s.agent_url_list)})")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in ("SIGTERM", "SIGINT"):
        with contextlib.suppress(NotImplementedError, AttributeError, RuntimeError):
            import signal as _signal
            loop.add_signal_handler(getattr(_signal, sig), stop.set)
    try:
        while not stop.is_set():
            if alive_file:
                with contextlib.suppress(OSError):
                    Path(alive_file).touch()
            interval = 2.0
            try:
                cfg = await store.load_config(pool)
                interval = cfg.interval_seconds
                if leader.is_leader:
                    await controller.cycle(cfg)
            except Exception:
                log.exception("autoscaler cycle failed")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=interval)
    finally:
        leader_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await leader_task
        await agents.close()
        await broker.aclose()
        await pool.close()
        log.info("autoscaler %s stopped (pid %d)", s.instance_id, os.getpid())
