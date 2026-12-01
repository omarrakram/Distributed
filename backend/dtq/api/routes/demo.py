"""Demonstration mode: run scenarios A–G and reset demo data."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from dtq.api.demo import SCENARIOS, reset_demo_data
from dtq.api.deps import ApiState, get_state, require_demo_admin
from dtq.common.http import ServiceError
from dtq.db import events_repo

router = APIRouter(prefix="/api/v1/demo", tags=["demo"])


@router.get("/scenarios")
async def scenarios(st: ApiState = Depends(get_state)):
    last = {r["scenario"]: dict(r) for r in await st.pool.fetch(
        """SELECT DISTINCT ON (scenario) id, scenario, status, started_at, finished_at, error
             FROM demo_runs ORDER BY scenario, started_at DESC""")}
    return {
        "demo_mode": st.settings.demo_mode,
        "running": st.demo.current_key if st.demo.busy() else None,
        "scenarios": [{"key": s.key, "title": s.title, "description": s.description,
                       "duration_hint_s": s.duration_hint_s, "last_run": last.get(s.key)}
                      for s in SCENARIOS.values()],
    }


@router.post("/scenarios/{key}/run", status_code=202, dependencies=[Depends(require_demo_admin)])
async def run_scenario(key: str, st: ApiState = Depends(get_state)):
    key = key.upper()
    if key not in SCENARIOS:
        raise ServiceError(404, "unknown_scenario", f"scenario {key} does not exist (A–G)")
    if st.demo.busy():
        raise ServiceError(409, "scenario_running", f"scenario {st.demo.current_key} is still running")
    run_id = await st.demo.start(key)
    return {"run_id": run_id, "scenario": key}


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID, st: ApiState = Depends(get_state)):
    row = await st.pool.fetchrow("SELECT * FROM demo_runs WHERE id = $1", run_id)
    if row is None:
        raise ServiceError(404, "not_found", "demo run not found")
    return dict(row)


@router.get("/runs")
async def list_runs(st: ApiState = Depends(get_state)):
    rows = await st.pool.fetch(
        "SELECT id, scenario, status, started_at, finished_at, error FROM demo_runs ORDER BY started_at DESC LIMIT 50")
    return [dict(r) for r in rows]


@router.post("/reset", dependencies=[Depends(require_demo_admin)])
async def reset(st: ApiState = Depends(get_state)):
    if st.demo.busy():
        raise ServiceError(409, "scenario_running", "wait for the running scenario to finish")
    result = await reset_demo_data(st.pool)
    await events_repo.emit(st.pool, "WARNING", "api", "demo.reset",
                           f"Demo data reset: {result['tasks_deleted']} demo task(s) removed", details=result)
    return result
