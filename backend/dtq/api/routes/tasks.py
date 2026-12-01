"""Task submission and inspection (producer side of the system)."""

from __future__ import annotations

from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import ValidationError

from dtq.api.deps import ApiState, get_state
from dtq.api.schemas import BatchCreate, TaskCreate
from dtq.common.http import ServiceError
from dtq.common.task_specs import TASK_TYPES, UnknownTaskType, validate_payload
from dtq.db import tasks_repo

router = APIRouter(prefix="/api/v1", tags=["tasks"])

STATUSES = ("PENDING", "ASSIGNED", "RUNNING", "COMPLETED", "RETRY_WAIT", "FAILED")


def _validate(task_type: str, payload: dict, timeout_seconds: int | None) -> tuple[dict, int]:
    try:
        normalised, default_timeout = validate_payload(task_type, payload)
    except UnknownTaskType as exc:
        raise ServiceError(422, "unknown_task_type", str(exc)) from None
    except ValidationError as exc:
        details = [{"loc": ["payload", *e["loc"]], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        raise ServiceError(422, "invalid_payload", f"invalid payload for {task_type}", details) from None
    return normalised, timeout_seconds or default_timeout


@router.get("/task-types")
async def task_types():
    return [
        {"type": spec.name, "title": spec.title, "kind": spec.kind, "description": spec.description,
         "example": spec.example, "schema": spec.schema()}
        for spec in TASK_TYPES.values()
    ]


@router.post("/tasks", status_code=201)
async def submit_task(body: TaskCreate, response: Response, st: ApiState = Depends(get_state),
                      idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    key = body.idempotency_key or idempotency_key
    if key is not None and not (1 <= len(key) <= 200):
        raise ServiceError(422, "invalid_idempotency_key", "Idempotency-Key must be 1..200 characters")
    payload, timeout = _validate(body.type, body.payload, body.timeout_seconds)
    async with st.pool.acquire() as conn:
        try:
            task, created = await tasks_repo.submit(
                conn, task_id=uuid4(), task_type=body.type, payload=payload, namespace=body.namespace,
                priority=body.priority, max_attempts=body.max_attempts, timeout_seconds=timeout,
                idempotency_key=key,
            )
        except tasks_repo.IdempotencyConflict as exc:
            raise ServiceError(409, "idempotency_conflict", str(exc), {"task_id": str(exc.existing_id)}) from None
    if not created:
        response.status_code = 200
        response.headers["Idempotent-Replayed"] = "true"
    return task


@router.post("/tasks/batch", status_code=201)
async def submit_batch(body: BatchCreate, st: ApiState = Depends(get_state)):
    items = body.expand()
    if len(items) > st.settings.max_batch:
        raise ServiceError(422, "batch_too_large", f"at most {st.settings.max_batch} tasks per batch")
    rows = []
    for i, item in enumerate(items):
        try:
            payload, timeout = _validate(item.type, item.payload, item.timeout_seconds)
        except ServiceError as exc:
            exc.message = f"task #{i}: {exc.message}"
            raise
        rows.append({"id": uuid4(), "type": item.type, "payload": payload, "priority": item.priority,
                     "max_attempts": item.max_attempts, "timeout_seconds": timeout})
    batch_id = uuid4()
    async with st.pool.acquire() as conn:
        ids = await tasks_repo.submit_batch(conn, batch_id=batch_id, items=rows, namespace=body.namespace)
    return {"batch_id": batch_id, "count": len(ids), "task_ids": ids}


@router.get("/tasks")
async def list_tasks(st: ApiState = Depends(get_state),
                     status: list[Literal[STATUSES]] | None = Query(None),  # type: ignore[valid-type]
                     type: str | None = None, namespace: str | None = None, batch_id: UUID | None = None,
                     worker_id: UUID | None = None, q: str | None = Query(None, max_length=200),
                     retried: bool | None = None, limit: int = Query(50, ge=1, le=500),
                     offset: int = Query(0, ge=0), order: Literal["created_desc", "created_asc"] = "created_desc"):
    async with st.pool.acquire() as conn:
        items, total = await tasks_repo.list_tasks(
            conn, statuses=status, task_type=type, namespace=namespace, batch_id=batch_id, worker_id=worker_id,
            q=q, retried=retried, limit=limit, offset=offset, order=order,
        )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/tasks/{task_id}")
async def get_task(task_id: UUID, st: ApiState = Depends(get_state)):
    async with st.pool.acquire() as conn:
        task = await tasks_repo.get_task_detail(conn, task_id)
    if task is None:
        raise ServiceError(404, "not_found", f"task {task_id} not found")
    return task


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: UUID, include_tasks: bool = False, st: ApiState = Depends(get_state)):
    async with st.pool.acquire() as conn:
        summary = await tasks_repo.batch_summary(conn, batch_id, include_tasks)
    if summary is None:
        raise ServiceError(404, "not_found", f"batch {batch_id} not found")
    return summary
