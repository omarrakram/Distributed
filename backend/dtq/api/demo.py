"""Automated, self-verifying demonstration scenarios A–G (namespace ``demo``).

Each scenario drives the real system (real workers, real faults), records every
step in ``demo_runs.steps`` and as ``component=demo`` events, measures what
happened from database records, and finishes PASSED or FAILED with a reason.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from uuid import UUID, uuid4

import httpx

from dtq.autoscaler import store as scaling_store
from dtq.common.task_specs import validate_payload
from dtq.db import events_repo, tasks_repo
from dtq.db.pool import dumps

log = logging.getLogger("dtq.api.demo")
NS = "demo"


class ScenarioFailed(Exception):
    pass


@dataclass
class Scenario:
    key: str
    title: str
    description: str
    duration_hint_s: int
    fn: Callable[["DemoContext"], Awaitable[dict]]


class DemoContext:
    def __init__(self, st, run_id: UUID) -> None:
        self.st = st
        self.pool = st.pool
        self.run_id = run_id
        self.steps: list[dict] = []
        self.t0 = time.monotonic()

    # --------------------------------------------------------------- logging
    async def step(self, message: str, level: str = "INFO", **data: Any) -> None:
        entry = {"t": round(time.monotonic() - self.t0, 2), "at": datetime.now(timezone.utc).isoformat(),
                 "level": level, "message": message, "data": json.loads(dumps(data)) if data else {}}
        self.steps.append(entry)
        await self.pool.execute("UPDATE demo_runs SET steps = $2 WHERE id = $1", self.run_id, self.steps)
        await events_repo.emit(self.pool, level, "demo", "demo.step", message, namespace=NS,
                               details={"run_id": str(self.run_id), **entry["data"]})

    def check(self, condition: bool, message: str) -> None:
        if not condition:
            raise ScenarioFailed(message)

    # ------------------------------------------------------------- utilities
    async def wait_for(self, predicate: Callable[[], Awaitable[Any]], timeout: float, what: str,
                       interval: float = 0.5) -> Any:
        deadline = time.monotonic() + timeout
        while True:
            value = await predicate()
            if value:
                return value
            if time.monotonic() > deadline:
                raise ScenarioFailed(f"timed out after {timeout:.0f}s waiting for {what}")
            await asyncio.sleep(interval)

    async def active_workers(self) -> list[dict]:
        rows = await self.pool.fetch(
            "SELECT id, name, agent_id, capacity FROM workers WHERE status = 'ACTIVE' ORDER BY registered_at")
        return [dict(r) for r in rows]

    async def ensure_workers(self, n: int, timeout: float = 90) -> list[dict]:
        workers = await self.active_workers()
        if len(workers) >= n:
            return workers
        cfg = await scaling_store.config_row(self.pool)
        if cfg["mode"] == "manual" and cfg["manual_target"] < n:
            await scaling_store.update_config(self.pool, {"manual_target": n}, "demo")
            await self.step(f"Raised manual capacity target to {n} workers")
        elif cfg["mode"] == "auto" and cfg["min_workers"] < n:
            await scaling_store.update_config(self.pool, {"min_workers": n}, "demo")
            await self.step(f"Raised autoscaler min_workers to {n}")
        await self.step(f"Waiting for {n} active workers (currently {len(workers)})")

        async def enough():
            ws = await self.active_workers()
            return ws if len(ws) >= n else None

        return await self.wait_for(enough, timeout, f"{n} active workers")

    async def submit(self, task_type: str, payload: dict, max_attempts: int = 3, timeout_seconds: int | None = None,
                     idempotency_key: str | None = None) -> UUID:
        normalised, default_timeout = validate_payload(task_type, payload)
        async with self.pool.acquire() as conn:
            task, _ = await tasks_repo.submit(
                conn, task_id=uuid4(), task_type=task_type, payload=normalised, namespace=NS, priority=0,
                max_attempts=max_attempts, timeout_seconds=timeout_seconds or default_timeout,
                idempotency_key=idempotency_key)
        return task["id"]

    async def statuses(self, ids: list[UUID]) -> dict[UUID, str]:
        rows = await self.pool.fetch("SELECT id, status FROM tasks WHERE id = ANY($1::uuid[])", ids)
        return {r["id"]: r["status"] for r in rows}

    async def wait_done(self, ids: list[UUID], timeout: float, what: str = "tasks to finish") -> dict:
        async def done():
            s = await self.statuses(ids)
            return s if all(v in ("COMPLETED", "FAILED") for v in s.values()) and len(s) == len(ids) else None

        return await self.wait_for(done, timeout, what)

    async def detail(self, task_id: UUID) -> dict:
        async with self.pool.acquire() as conn:
            return await tasks_repo.get_task_detail(conn, task_id)

    async def agent_url_for(self, worker: dict) -> str:
        url = await self.st.agents.locate(worker["agent_id"], worker["name"])
        self.check(url is not None, f"worker {worker['name']} is not managed by a reachable agent")
        return url

    async def apply_config(self, changes: dict, why: str) -> dict:
        before = await scaling_store.config_row(self.pool)
        after = await scaling_store.update_config(self.pool, changes, "demo")
        await scaling_store.record_decision(self.pool, mode=after["mode"], action="config_change",
                                            from_workers=before["manual_target"], to_workers=after["manual_target"],
                                            reason=f"demo: {why}: {changes}", outcome="recorded")
        return before


def _max_concurrency(intervals: list[tuple[float, float]]) -> int:
    points = sorted([(s, 1) for s, _ in intervals] + [(e, -1) for _, e in intervals])
    best = cur = 0
    for _, delta in points:
        cur += delta
        best = max(best, cur)
    return best


def _digest(result: Any) -> str:
    return hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()


# ===================================================================== scenarios
async def scenario_a(ctx: DemoContext) -> dict:
    workers = await ctx.ensure_workers(3)
    await ctx.step(f"{len(workers)} independent workers are active: {', '.join(w['name'] for w in workers)}")
    ids = [await ctx.submit("delay", {"seconds": 3}) for _ in range(12)]
    ids += [await ctx.submit("prime_count", {"start": 0, "end": 1_500_000}) for _ in range(3)]
    await ctx.step(f"Submitted a batch of {len(ids)} tasks (12 × delay 3s, 3 × prime_count)", task_count=len(ids))
    t0 = time.monotonic()
    await ctx.wait_done(ids, 120)
    makespan = time.monotonic() - t0
    rows = await ctx.pool.fetch(
        """SELECT w.name, a.started_at, a.finished_at FROM task_attempts a JOIN workers w ON w.id = a.worker_id
            WHERE a.task_id = ANY($1::uuid[]) AND a.status = 'SUCCEEDED'""", ids)
    per_worker: dict[str, int] = {}
    for r in rows:
        per_worker[r["name"]] = per_worker.get(r["name"], 0) + 1
    concurrency = _max_concurrency([(r["started_at"].timestamp(), r["finished_at"].timestamp()) for r in rows])
    serial = sum((r["finished_at"] - r["started_at"]).total_seconds() for r in rows)
    await ctx.step(f"All {len(ids)} tasks completed in {makespan:.1f}s; executed by {len(per_worker)} workers "
                   f"with up to {concurrency} tasks running simultaneously", per_worker=per_worker)
    ctx.check(len(per_worker) >= 3, f"only {len(per_worker)} distinct workers executed tasks")
    ctx.check(concurrency >= 3, f"maximum concurrency was only {concurrency}")
    return {"tasks": len(ids), "distinct_workers": len(per_worker), "per_worker": per_worker,
            "max_concurrency": concurrency, "makespan_s": round(makespan, 2),
            "sum_of_execution_s": round(serial, 2), "parallel_speedup": round(serial / makespan, 2)}


async def scenario_b(ctx: DemoContext) -> dict:
    await ctx.ensure_workers(3)
    ids = [await ctx.submit("delay", {"seconds": 15}) for _ in range(6)]
    await ctx.step("Submitted 6 long-running tasks (delay 15s) so that workers are busy")

    async def running_victim():
        row = await ctx.pool.fetchrow(
            """SELECT w.id, w.name, w.agent_id, t.id AS task_id FROM tasks t JOIN workers w ON w.id = t.assigned_worker_id
                WHERE t.id = ANY($1::uuid[]) AND t.status = 'RUNNING' AND w.status = 'ACTIVE'
                  AND t.started_at < now() - interval '2 seconds' ORDER BY t.started_at LIMIT 1""", ids)
        return dict(row) if row else None

    victim = await ctx.wait_for(running_victim, 60, "a busy worker")
    affected = [r["id"] for r in await ctx.pool.fetch(
        "SELECT id FROM tasks WHERE id = ANY($1::uuid[]) AND assigned_worker_id = $2 AND status IN ('ASSIGNED','RUNNING')",
        ids, victim["id"])]
    url = await ctx.agent_url_for(victim)
    killed_at = await ctx.pool.fetchval("SELECT now()")
    await ctx.st.agents.kill(url, victim["name"])
    await events_repo.emit(ctx.pool, "CRITICAL", "fault-injection", "worker.killed",
                           f"FAULT INJECTION (scenario B): worker {victim['name']} killed with SIGKILL",
                           worker_id=victim["id"], namespace=NS)
    await ctx.step(f"Killed busy worker {victim['name']} (SIGKILL) while it was executing {len(affected)} task(s)",
                   level="WARNING", worker=victim["name"], affected=[str(a) for a in affected])
    await ctx.step("Waiting for heartbeat-timeout detection, lease recovery and re-execution on another worker")
    await ctx.wait_done(ids, 150, "all tasks (including recovered ones) to complete")
    measurements = []
    for task_id in affected:
        d = await ctx.detail(task_id)
        attempts = d["attempts"]
        lost = next((a for a in attempts if a["worker_id"] == victim["id"]), None)
        final = attempts[-1]
        ctx.check(d["status"] == "COMPLETED", f"recovered task {task_id} ended {d['status']}")
        ctx.check(lost is not None and lost["status"] == "LOST",
                  f"attempt on the killed worker should be LOST, got {lost and lost['status']}")
        ctx.check(final["worker_id"] != victim["id"] and final["status"] == "SUCCEEDED",
                  "the task must be completed by a different worker")
        measurements.append({
            "task_id": str(task_id), "lost_attempt": lost["attempt_no"], "error_type": lost["error_type"],
            "recovered_by": final["worker_name"],
            "detection_delay_s": round((lost["finished_at"] - killed_at).total_seconds(), 2),
            "reassignment_delay_s": round((final["started_at"] - killed_at).total_seconds(), 2),
            "completion_after_kill_s": round((d["completed_at"] - killed_at).total_seconds(), 2),
        })
    for m in measurements:
        await ctx.step(f"Task {m['task_id'][:8]}: attempt {m['lost_attempt']} LOST ({m['error_type']}) after "
                       f"{m['detection_delay_s']}s, re-executed by {m['recovered_by']} "
                       f"{m['reassignment_delay_s']}s after the crash", **m)
    ctx.check(bool(measurements), "the killed worker held no task")
    return {"killed_worker": victim["name"], "affected_tasks": len(affected), "recovered_tasks": len(measurements),
            "all_completed": True, "measurements": measurements}


async def scenario_c(ctx: DemoContext) -> dict:
    await ctx.ensure_workers(1)
    perm = await ctx.submit("fail_permanent", {"message": "scenario C permanent failure", "retryable": True,
                                               "seconds": 0.3}, max_attempts=3)
    trans = await ctx.submit("fail_transient", {"fail_times": 2, "seconds": 0.3}, max_attempts=4)
    await ctx.step("Submitted a permanently failing task (max_attempts=3) and a transient one (fails twice)")
    await ctx.wait_done([perm, trans], 90)
    d = await ctx.detail(perm)
    attempts = d["attempts"]
    gaps = [round((attempts[i]["assigned_at"] - attempts[i - 1]["finished_at"]).total_seconds(), 2)
            for i in range(1, len(attempts))]
    path = [f"{t['from_status'] or '∅'}→{t['to_status']}" for t in d["transitions"]]
    await ctx.step(f"Permanent task: {d['status']} after {d['attempt_count']} attempts; backoff gaps {gaps}s",
                   transitions=path)
    ctx.check(d["status"] == "FAILED", f"expected FAILED, got {d['status']}")
    ctx.check(d["attempt_count"] == 3, f"expected exactly 3 attempts, got {d['attempt_count']}")
    ctx.check(all(a["status"] == "FAILED" for a in attempts), "all attempts should be FAILED")
    ctx.check("RETRY_WAIT→FAILED" in path, "terminal transition RETRY_WAIT→FAILED missing")
    ctx.check(len(gaps) == 2 and gaps[1] > gaps[0], f"backoff should grow between retries, gaps={gaps}")
    t = await ctx.detail(trans)
    await ctx.step(f"Transient task: {t['status']} on attempt {t['attempt_count']} after 2 planned failures")
    ctx.check(t["status"] == "COMPLETED" and t["attempt_count"] == 3, "transient task should succeed on attempt 3")
    return {"permanent": {"status": d["status"], "attempts": d["attempt_count"], "backoff_gaps_s": gaps,
                          "transitions": path, "last_error": d["last_error"]},
            "transient": {"status": t["status"], "attempts": t["attempt_count"]}}


DEMO_SCALING = {"mode": "auto", "min_workers": 3, "max_workers": 8, "scale_up_sustain_seconds": 3,
                "cooldown_seconds": 6, "scale_down_sustain_seconds": 8, "scale_up_backlog_per_worker": 2.0,
                "scale_up_utilization": 0.75, "scale_down_utilization": 0.25, "interval_seconds": 1.0}


async def scenario_d(ctx: DemoContext) -> dict:
    before = await ctx.apply_config(DEMO_SCALING, "demonstration-speed thresholds (restored by scenario E)")
    await ctx.step("Autoscaling enabled: min 3, max 8, scale-up after 3s of sustained backlog, cooldown 6s",
                   previous_config={k: before[k] for k in DEMO_SCALING})
    start_workers = len(await ctx.ensure_workers(3))
    ids = [await ctx.submit("delay", {"seconds": 4}) for _ in range(70)]
    await ctx.step(f"Generated sustained workload: 70 × delay 4s with {start_workers} workers "
                   f"(capacity far below demand)")
    t0 = await ctx.pool.fetchval("SELECT now()")

    async def scaled():
        n = await ctx.pool.fetchval("SELECT count(*) FROM workers WHERE status = 'ACTIVE'")
        return n if n > start_workers else None

    n = await ctx.wait_for(scaled, 90, "additional workers to join")
    await ctx.step(f"Autoscaler added capacity: {n} active workers (new worker processes registered)")
    peak = n
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        statuses = await ctx.statuses(ids)
        peak = max(peak, await ctx.pool.fetchval("SELECT count(*) FROM workers WHERE status = 'ACTIVE'"))
        if all(s in ("COMPLETED", "FAILED") for s in statuses.values()):
            break
        await asyncio.sleep(1)
    decisions = await ctx.pool.fetch(
        "SELECT ts, from_workers, to_workers, reason FROM scaling_decisions WHERE action = 'scale_up' AND ts >= $1 ORDER BY id",
        t0)
    for d in decisions:
        await ctx.step(f"scale_up {d['from_workers']}→{d['to_workers']}: {d['reason']}")
    ctx.check(len(decisions) >= 1, "no scale_up decision was recorded")
    ctx.check(peak > start_workers, "worker count did not increase")
    return {"initial_workers": start_workers, "peak_workers": peak, "scale_up_decisions": len(decisions),
            "previous_config": {k: before[k] for k in DEMO_SCALING}}


async def scenario_e(ctx: DemoContext) -> dict:
    cfg = await scaling_store.config_row(ctx.pool)
    if cfg["mode"] != "auto":
        await ctx.apply_config({"mode": "auto"}, "scale-down needs automatic mode")
    start = await ctx.pool.fetchval("SELECT count(*) FROM workers WHERE status = 'ACTIVE'")
    min_workers = (await scaling_store.config_row(ctx.pool))["min_workers"]
    await ctx.step(f"{start} active workers; waiting for the backlog to drain and idle workers to be removed "
                   f"(min_workers = {min_workers})")
    t0 = await ctx.pool.fetchval("SELECT now()")

    async def drained():
        return await ctx.pool.fetchval(
            "SELECT count(*) = 0 FROM tasks WHERE status IN ('PENDING','ASSIGNED','RUNNING','RETRY_WAIT')")

    await ctx.wait_for(drained, 120, "the queue to drain")

    async def at_min():
        n = await ctx.pool.fetchval("SELECT count(*) FROM workers WHERE status IN ('ACTIVE','SUSPECT','DRAINING')")
        return n <= min_workers

    await ctx.wait_for(at_min, 240, f"capacity to return to {min_workers} workers", interval=1)
    decisions = await ctx.pool.fetch(
        "SELECT from_workers, to_workers, reason FROM scaling_decisions WHERE action = 'scale_down' AND ts >= $1 ORDER BY id",
        t0)
    for d in decisions:
        await ctx.step(f"scale_down {d['from_workers']}→{d['to_workers']}: {d['reason']}")
    interrupted = await ctx.pool.fetchval(
        """SELECT count(*) FROM task_attempts a JOIN tasks t ON t.id = a.task_id
            WHERE t.namespace = 'demo' AND a.assigned_at >= $1::timestamptz - interval '5 minutes'
              AND a.error_type IN ('WORKER_SHUTDOWN', 'WORKER_STOPPED')""", t0)
    stopped = await ctx.pool.fetchval(
        "SELECT count(*) FROM workers WHERE status = 'STOPPED' AND stopped_at >= $1", t0)
    await ctx.step(f"{stopped} worker(s) drained and stopped gracefully; {interrupted} task(s) interrupted by scale-down")
    ctx.check(start <= min_workers or len(decisions) >= 1, "no scale_down decision recorded")
    ctx.check(interrupted == 0, f"{interrupted} running task(s) were interrupted by scale-down")
    last_d = await ctx.pool.fetchrow(
        "SELECT summary FROM demo_runs WHERE scenario = 'D' AND status = 'passed' ORDER BY started_at DESC LIMIT 1")
    if last_d and last_d["summary"].get("previous_config"):
        prev = last_d["summary"]["previous_config"]
        await ctx.apply_config({k: v for k, v in prev.items() if k != "mode"}, "restore thresholds after demo")
        await ctx.step("Restored the autoscaler thresholds that were active before scenario D")
    return {"workers_before": start, "workers_after": min_workers, "scale_down_decisions": len(decisions),
            "stopped_gracefully": stopped, "interrupted_tasks": interrupted}


async def scenario_f(ctx: DemoContext) -> dict:
    await ctx.ensure_workers(2)
    ids = [await ctx.submit("sha256", {"data": f"persist-{i}", "iterations": 50_000}) for i in range(4)]
    ids += [await ctx.submit("delay", {"seconds": 6}) for _ in range(4)]
    await ctx.step("Submitted 8 tasks (4 hashing, 4 × delay 6s)")

    async def some_done():
        s = await ctx.statuses(ids)
        return sum(v == "COMPLETED" for v in s.values()) >= 4

    await ctx.wait_for(some_done, 60, "first results to be committed")
    committed = {r["id"]: _digest(r["result"]) for r in await ctx.pool.fetch(
        "SELECT id, result FROM tasks WHERE id = ANY($1::uuid[]) AND status = 'COMPLETED'", ids)}
    in_flight = sum(1 for v in (await ctx.statuses(ids)).values() if v not in ("COMPLETED", "FAILED"))
    await ctx.step(f"Snapshot: {len(committed)} committed results recorded; {in_flight} task(s) still in flight")
    restarted = False
    invs = [i for i in await ctx.st.agents.inventories() if i.ok and i.backend == "docker"]
    if invs:
        await ctx.st.agents.restart_service(invs[0].url, "broker")
        await ctx.step("Restarting the broker container (all broker in-memory state is lost)", level="WARNING")

        async def broker_down():
            try:
                r = await ctx.st.broker.get("/health", timeout=2)
                return r.status_code != 200
            except httpx.HTTPError:
                return True

        try:
            await ctx.wait_for(broker_down, 20, "broker to go down", interval=0.2)
        except ScenarioFailed:
            pass
        restarted = True

        async def broker_up():
            try:
                r = await ctx.st.broker.get("/health", timeout=2)
                return r.status_code == 200
            except httpx.HTTPError:
                return False

        await ctx.wait_for(broker_up, 90, "broker to come back")
        await ctx.step("Broker is back; workers reconnect and continue")
    else:
        await ctx.step("No docker-backed agent: broker restart skipped (restart it manually to observe recovery)",
                       level="WARNING")
    await ctx.wait_done(ids, 120, "all tasks to complete after the restart")
    after = {r["id"]: _digest(r["result"]) for r in await ctx.pool.fetch(
        "SELECT id, result FROM tasks WHERE id = ANY($1::uuid[]) AND status = 'COMPLETED'", ids)}
    unchanged = all(after.get(k) == v for k, v in committed.items())
    retried = await ctx.pool.fetchval("SELECT count(*) FROM tasks WHERE id = ANY($1::uuid[]) AND attempt_count > 1", ids)
    await ctx.step(f"After restart: {len(after)}/{len(ids)} completed; committed results unchanged = {unchanged}; "
                   f"{retried} task(s) needed another attempt")
    ctx.check(unchanged, "a committed result changed across the restart")
    ctx.check(len(after) == len(ids), "not every task completed after the restart")
    await ctx.step("Tip: also run `docker compose restart api` or `docker compose down && docker compose up -d` "
                   "and re-open these tasks — they are read back from PostgreSQL.")
    return {"tasks": len(ids), "committed_before_restart": len(committed), "in_flight_at_restart": in_flight,
            "broker_restarted": restarted, "results_unchanged": unchanged, "completed_after": len(after),
            "tasks_retried": retried}


async def scenario_g(ctx: DemoContext) -> dict:
    await ctx.ensure_workers(2)
    key = f"demo-g-{uuid4().hex[:8]}"
    first = await ctx.submit("sha256", {"data": "idempotent", "iterations": 1000}, idempotency_key=key)
    second = await ctx.submit("sha256", {"data": "idempotent", "iterations": 1000}, idempotency_key=key)
    conflict = False
    try:
        await ctx.submit("sha256", {"data": "DIFFERENT", "iterations": 1000}, idempotency_key=key)
    except tasks_repo.IdempotencyConflict:
        conflict = True
    await ctx.step(f"Idempotent submission: same key twice → same task ({first == second}); "
                   f"same key with a different payload rejected ({conflict})")
    ctx.check(first == second and conflict, "idempotency key protection failed")

    stats = (await ctx.st.broker.get("/v1/stats")).json()
    dead_after = stats["config"]["worker_dead_after_s"]
    task_id = await ctx.submit("delay", {"seconds": 8})

    async def running():
        row = await ctx.pool.fetchrow(
            """SELECT w.id, w.name, w.agent_id FROM tasks t JOIN workers w ON w.id = t.assigned_worker_id
                WHERE t.id = $1 AND t.status = 'RUNNING'""", task_id)
        return dict(row) if row else None

    victim = await ctx.wait_for(running, 60, "the task to start")
    pause_s = dead_after + 14
    url = await ctx.agent_url_for(victim)
    await ctx.st.agents.pause(url, victim["name"], pause_s)
    paused_at = time.monotonic()
    await ctx.step(f"Froze {victim['name']} for {pause_s:.0f}s while it executes the task (simulated unresponsive "
                   f"node / partition): the broker will suspect it, declare it dead and reassign the task",
                   level="WARNING")
    await ctx.wait_done([task_id], 90, "the task to be completed by another worker")
    d = await ctx.detail(task_id)
    final = d["attempts"][-1]
    ctx.check(d["status"] == "COMPLETED" and final["worker_id"] != victim["id"],
              "task should be completed by a different worker")
    committed_digest = _digest(d["result"])
    await ctx.step(f"Task completed by {final['worker_name']} on attempt {final['attempt_no']}; "
                   f"waiting for {victim['name']} to wake up and send its stale messages")
    await asyncio.sleep(max(0.0, pause_s - (time.monotonic() - paused_at)) + 6)
    natural = await ctx.pool.fetch(
        "SELECT event_type, message FROM system_events WHERE task_id = $1 AND event_type LIKE 'task.stale_%' ORDER BY id",
        task_id)
    for e in natural:
        await ctx.step(f"Broker rejected a stale message from the revived worker: {e['message']}", level="WARNING")

    old = d["attempts"][0]
    forged = {"forged": True}
    r_old = await ctx.st.broker.post(f"/v1/tasks/{task_id}/complete", json={
        "worker_id": str(old["worker_id"]), "attempt_id": str(old["id"]), "fencing_token": old["attempt_no"],
        "result": forged, "duration_ms": 1})
    await ctx.step(f"Replayed COMPLETE from the stale attempt {old['attempt_no']} (fencing token "
                   f"{old['attempt_no']}) → HTTP {r_old.status_code} {r_old.json().get('error', {}).get('code', '')}")
    r_dup = await ctx.st.broker.post(f"/v1/tasks/{task_id}/complete", json={
        "worker_id": str(final["worker_id"]), "attempt_id": str(final["id"]), "fencing_token": final["attempt_no"],
        "result": forged, "duration_ms": 1})
    await ctx.step(f"Replayed duplicate COMPLETE from the committing attempt {final['attempt_no']} → "
                   f"HTTP {r_dup.status_code} {r_dup.json()}")
    after = await ctx.detail(task_id)
    unchanged = _digest(after["result"]) == committed_digest
    await ctx.step(f"Committed result unchanged after the stale and duplicate messages: {unchanged}")
    ctx.check(r_old.status_code == 409, "stale COMPLETE was not rejected")
    ctx.check(r_dup.status_code == 200 and r_dup.json().get("status") == "duplicate",
              "duplicate COMPLETE was not acknowledged idempotently")
    ctx.check(unchanged, "the committed result was modified")
    return {"idempotent_submission": first == second, "idempotency_conflict_rejected": conflict,
            "paused_worker": victim["name"], "recovered_by": final["worker_name"],
            "natural_stale_rejections": [e["event_type"] for e in natural],
            "stale_replay_status": r_old.status_code, "duplicate_replay_status": r_dup.status_code,
            "result_unchanged": unchanged}


SCENARIOS: dict[str, Scenario] = {s.key: s for s in (
    Scenario("A", "Distributed processing", "Submit a batch and show simultaneous execution on ≥3 independent workers.", 30, scenario_a),
    Scenario("B", "Worker crash recovery", "Kill a busy worker (SIGKILL); its unfinished task is detected, reassigned and completed elsewhere.", 60, scenario_b),
    Scenario("C", "Retry exhaustion", "A permanently failing task is retried with growing backoff, then FAILED; a transient one succeeds.", 15, scenario_c),
    Scenario("D", "Dynamic scale-up", "Sustained backlog makes the autoscaler start additional real worker processes.", 60, scenario_d),
    Scenario("E", "Dynamic scale-down", "When load disappears, idle workers are drained and removed down to the minimum.", 90, scenario_e),
    Scenario("F", "Persistence", "Restart the broker mid-run: committed results survive and in-flight work completes.", 60, scenario_f),
    Scenario("G", "Duplicate protection", "Idempotent submission, a revived stale worker and replayed acks cannot overwrite the committed result.", 60, scenario_g),
)}


class DemoRunner:
    def __init__(self, st) -> None:
        self.st = st
        self.current: asyncio.Task | None = None
        self.current_key: str | None = None

    def busy(self) -> bool:
        return self.current is not None and not self.current.done()

    async def start(self, key: str) -> UUID:
        scenario = SCENARIOS[key]
        run_id = await self.st.pool.fetchval(
            "INSERT INTO demo_runs (scenario, status) VALUES ($1, 'running') RETURNING id", key)
        ctx = DemoContext(self.st, run_id)
        self.current_key = key
        self.current = asyncio.create_task(self._run(scenario, ctx))
        return run_id

    async def _run(self, scenario: Scenario, ctx: DemoContext) -> None:
        await events_repo.emit(ctx.pool, "INFO", "demo", "demo.started",
                               f"Scenario {scenario.key} — {scenario.title} started", namespace=NS,
                               details={"run_id": str(ctx.run_id)})
        try:
            summary = await scenario.fn(ctx)
            status, error = "passed", None
        except ScenarioFailed as exc:
            summary, status, error = {}, "failed", str(exc)
        except Exception as exc:  # noqa: BLE001
            log.exception("scenario %s crashed", scenario.key)
            summary, status, error = {}, "failed", f"{type(exc).__name__}: {exc}"
        if error:
            await ctx.step(f"FAILED: {error}", level="ERROR")
        else:
            await ctx.step("PASSED: all checks satisfied")
        await ctx.pool.execute(
            "UPDATE demo_runs SET status = $2, finished_at = clock_timestamp(), summary = $3, error = $4 WHERE id = $1",
            ctx.run_id, status, json.loads(dumps(summary)), error)
        await events_repo.emit(ctx.pool, "INFO" if status == "passed" else "ERROR", "demo", f"demo.{status}",
                               f"Scenario {scenario.key} — {scenario.title} {status.upper()}", namespace=NS,
                               details={"run_id": str(ctx.run_id), "error": error})


async def reset_demo_data(pool) -> dict:
    async with pool.acquire() as conn:
        async with conn.transaction():
            events = await conn.execute(
                """DELETE FROM system_events WHERE namespace = 'demo' OR component = 'demo'
                       OR task_id IN (SELECT id FROM tasks WHERE namespace = 'demo')""")
            tasks = await conn.execute("DELETE FROM tasks WHERE namespace = 'demo'")
            runs = await conn.execute("DELETE FROM demo_runs")
    return {"tasks_deleted": int(tasks.split()[-1]), "events_deleted": int(events.split()[-1]),
            "runs_deleted": int(runs.split()[-1])}
