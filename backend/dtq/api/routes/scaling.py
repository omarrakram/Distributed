"""Autoscaling configuration and status (the autoscaler process acts on these settings)."""

from __future__ import annotations

import asyncpg
from fastapi import APIRouter, Depends, Query

from dtq.api.deps import ApiState, get_state, require_admin
from dtq.api.schemas import ModeUpdate, ScalingConfigUpdate, TargetUpdate
from dtq.autoscaler import store
from dtq.common.http import ServiceError
from dtq.db import events_repo

router = APIRouter(prefix="/api/v1", tags=["scaling"])


async def scaling_snapshot(st: ApiState) -> dict:
    config = await store.config_row(st.pool)
    state = await store.load_state(st.pool)
    invs = await st.agents.inventories() if st.agents else []
    agents = [
        {"url": i.url, "ok": i.ok, "agent_id": i.agent_id, "backend": i.backend, "max_workers": i.max_workers,
         "error": i.error, "workers": i.workers}
        for i in invs
    ]
    managed = sum(1 for i in invs if i.ok for w in i.live if w["state"] != "stopping")
    return {
        "config": config,
        "state": {
            "desired_workers": state["desired_workers"], "actual_workers": state["actual_workers"],
            "managed_workers": managed, "leader_id": state["leader_id"], "heartbeat_at": state["heartbeat_at"],
            "heartbeat_age_s": state["heartbeat_age_s"], "pressure_since": state["pressure_since"],
            "idle_since": state["idle_since"], "last_scale_at": state["last_scale_at"],
            "last_decision": state["last_decision"], "last_metrics": state["last_metrics"],
        },
        "agents": agents,
    }


@router.get("/scaling")
async def get_scaling(st: ApiState = Depends(get_state)):
    return await scaling_snapshot(st)


async def _apply(st: ApiState, changes: dict, action: str, reason: str) -> dict:
    async with st.pool.acquire() as conn:
        async with conn.transaction():
            before = await store.config_row(conn)
            merged = before | changes
            if merged["min_workers"] > merged["max_workers"]:
                raise ServiceError(422, "invalid_config", "min_workers must be <= max_workers")
            if merged["scale_down_utilization"] >= merged["scale_up_utilization"]:
                raise ServiceError(422, "invalid_config", "scale_down_utilization must be < scale_up_utilization")
            try:
                after = await store.update_config(conn, changes, "dashboard")
            except asyncpg.CheckViolationError as exc:
                raise ServiceError(422, "invalid_config", f"rejected by database constraint: {exc}") from None
            diff = {k: [before[k], after[k]] for k in changes if before.get(k) != after.get(k)}
            await store.record_decision(conn, mode=after["mode"], action=action, from_workers=before["manual_target"],
                                        to_workers=after["manual_target"], reason=f"{reason}: {diff}",
                                        outcome="recorded")
            await events_repo.emit(conn, "INFO", "api", f"scaling.{action}", f"{reason}: {diff}", details=diff)
    return after


@router.put("/scaling/config", dependencies=[Depends(require_admin)])
async def update_config(body: ScalingConfigUpdate, st: ApiState = Depends(get_state)):
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise ServiceError(422, "empty_update", "no configuration fields supplied")
    return await _apply(st, changes, "config_change", "autoscaler configuration changed")


@router.post("/scaling/mode", dependencies=[Depends(require_admin)])
async def set_mode(body: ModeUpdate, st: ApiState = Depends(get_state)):
    changes: dict = {"mode": body.mode}
    if body.mode == "manual":
        state = await store.load_state(st.pool)
        changes["manual_target"] = max(0, min(16, state["actual_workers"] or state["desired_workers"]))
    return await _apply(st, changes, "mode_change", f"autoscaling mode set to {body.mode}")


@router.post("/scaling/target", dependencies=[Depends(require_admin)])
async def set_target(body: TargetUpdate, st: ApiState = Depends(get_state)):
    state = await store.load_state(st.pool)
    config = await store.config_row(st.pool)
    base = config["manual_target"] if config["mode"] == "manual" else state["desired_workers"]
    target = body.target if body.target is not None else base + body.delta
    target = max(0, min(16, target))
    return await _apply(st, {"mode": "manual", "manual_target": target}, "manual_target",
                        f"manual capacity set to {target} worker(s)")


@router.get("/scaling/decisions")
async def decisions(limit: int = Query(100, ge=1, le=1000), st: ApiState = Depends(get_state)):
    return await store.recent_decisions(st.pool, limit)
