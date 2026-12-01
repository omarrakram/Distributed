"""Worker registry views, graceful drain and fault injection."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from dtq.api.deps import ApiState, get_state, require_admin, require_demo_admin
from dtq.api.schemas import PauseRequest
from dtq.agent.client import AgentError
from dtq.common.http import ServiceError
from dtq.db import events_repo, workers_repo

router = APIRouter(prefix="/api/v1", tags=["workers"])


def health_of(w: dict) -> str:
    return {"ACTIVE": "HEALTHY", "SUSPECT": "SUSPECT", "DRAINING": "DRAINING", "DEAD": "DEAD",
            "STOPPED": "STOPPED"}[w["status"]]


async def enrich_with_agents(st: ApiState, workers: list[dict]) -> list[dict]:
    """Attach the agent's view (process/container state) to each registered worker."""
    invs = await st.agents.inventories() if st.agents else []
    procs = {(inv.agent_id, w["name"]): w for inv in invs if inv.ok for w in inv.workers}
    for w in workers:
        w["health"] = health_of(w)
        managed = procs.get((w["agent_id"], w["name"]))
        w["managed"] = bool(managed)
        w["process_state"] = managed["state"] if managed else None
    return workers


@router.get("/workers")
async def list_workers(include_stopped: bool = False, st: ApiState = Depends(get_state)):
    workers = await workers_repo.list_workers(st.pool, include_stopped=include_stopped)
    return await enrich_with_agents(st, workers)


@router.get("/workers/{worker_id}")
async def get_worker(worker_id: UUID, st: ApiState = Depends(get_state)):
    async with st.pool.acquire() as conn:
        worker = await workers_repo.get_worker(conn, worker_id)
    if worker is None:
        raise ServiceError(404, "not_found", f"worker {worker_id} not found")
    (worker,) = await enrich_with_agents(st, [worker])
    return worker


async def _live_worker(st: ApiState, worker_id: UUID) -> dict:
    row = await st.pool.fetchrow("SELECT id, name, agent_id, status FROM workers WHERE id = $1", worker_id)
    if row is None:
        raise ServiceError(404, "not_found", f"worker {worker_id} not found")
    if row["status"] not in ("ACTIVE", "SUSPECT", "DRAINING"):
        raise ServiceError(409, "worker_not_live", f"worker {row['name']} is {row['status']}")
    return dict(row)


async def _agent_url(st: ApiState, row: dict) -> str:
    url = await st.agents.locate(row["agent_id"], row["name"])
    if url is None:
        raise ServiceError(409, "not_managed",
                           f"worker {row['name']} is not managed by a reachable agent; cannot control its process")
    return url


@router.post("/workers/{worker_id}/drain", status_code=202, dependencies=[Depends(require_admin)])
async def drain_worker(worker_id: UUID, st: ApiState = Depends(get_state)):
    row = await _live_worker(st, worker_id)
    command_id = await st.pool.fetchval(
        """INSERT INTO control_commands (command, args, requested_by)
           VALUES ('drain_worker', $1, 'dashboard') RETURNING id""",
        {"worker_id": str(worker_id)},
    )
    await events_repo.emit(st.pool, "INFO", "api", "worker.drain_requested",
                           f"Graceful stop of {row['name']} requested (command #{command_id})", worker_id=worker_id)
    return {"command_id": command_id, "worker": row["name"], "status": "queued"}


@router.post("/workers/{worker_id}/kill", dependencies=[Depends(require_demo_admin)])
async def kill_worker(worker_id: UUID, st: ApiState = Depends(get_state)):
    row = await _live_worker(st, worker_id)
    url = await _agent_url(st, row)
    killed_at = await st.pool.fetchval("SELECT now()")
    try:
        await st.agents.kill(url, row["name"])
    except AgentError as exc:
        raise ServiceError(502, "agent_error", str(exc)) from None
    await events_repo.emit(st.pool, "CRITICAL", "fault-injection", "worker.killed",
                           f"FAULT INJECTION: worker {row['name']} killed abruptly (SIGKILL)", worker_id=worker_id,
                           details={"killed_at": killed_at.isoformat()})
    return {"worker": row["name"], "killed_at": killed_at}


@router.post("/workers/{worker_id}/pause", dependencies=[Depends(require_demo_admin)])
async def pause_worker(worker_id: UUID, body: PauseRequest, st: ApiState = Depends(get_state)):
    row = await _live_worker(st, worker_id)
    url = await _agent_url(st, row)
    paused_at = await st.pool.fetchval("SELECT now()")
    try:
        await st.agents.pause(url, row["name"], body.seconds)
    except AgentError as exc:
        raise ServiceError(502, "agent_error", str(exc)) from None
    await events_repo.emit(st.pool, "CRITICAL", "fault-injection", "worker.paused",
                           f"FAULT INJECTION: worker {row['name']} frozen for {body.seconds:.0f}s "
                           f"(simulates an unresponsive node / network partition)",
                           worker_id=worker_id, details={"seconds": body.seconds, "paused_at": paused_at.isoformat()})
    return {"worker": row["name"], "paused_at": paused_at, "seconds": body.seconds}
