"""End-to-end flow through the public API to independent worker processes (and API restart)."""

from __future__ import annotations

import signal

import httpx
import pytest

from tests.helpers import wait_until
from tests.system.conftest import wait_workers

pytestmark = pytest.mark.system


async def test_api_to_workers_end_to_end_with_parallelism(stack, pool):
    stack.broker()
    stack.api()
    await stack.wait_http(f"{stack.broker_url}/health")
    await stack.wait_http(f"{stack.api_url}/api/v1/healthz")
    for i in range(3):
        stack.worker(f"w{i}", capacity=1)
    await wait_workers(pool, 3)
    async with httpx.AsyncClient(base_url=stack.api_url) as api:
        r = await api.post("/api/v1/tasks/batch", json={"template": {"type": "delay", "payload": {"seconds": 1}},
                                                        "count": 9})
        batch = r.json()["batch_id"]
        await wait_until(lambda: _batch_done(api, batch), timeout=40, message="batch completion")
        summary = (await api.get(f"/api/v1/batches/{batch}", params={"include_tasks": True})).json()
    assert summary["completed"] == 9
    assert len({t["worker_name"] for t in summary["tasks"]}) == 3
    span = await pool.fetchval("""SELECT EXTRACT(EPOCH FROM (max(completed_at) - min(started_at)))::float8
                                    FROM tasks WHERE batch_id=$1::uuid""", batch)
    assert span < 6  # 9 one-second tasks on 3 workers: ~3 s, far below the 9 s a single worker needs


async def _batch_done(api, batch_id):
    return (await api.get(f"/api/v1/batches/{batch_id}")).json()["done"]


async def test_api_restart_keeps_committed_state(stack, pool):
    stack.broker()
    stack.api()
    await stack.wait_http(f"{stack.broker_url}/health")
    await stack.wait_http(f"{stack.api_url}/api/v1/healthz")
    stack.worker("w")
    await wait_workers(pool, 1)
    async with httpx.AsyncClient(base_url=stack.api_url) as api:
        r = await api.post("/api/v1/tasks", json={"type": "sha256", "payload": {"data": "persist"}},
                           headers={"Idempotency-Key": "restart-test"})
        tid = r.json()["id"]
        await wait_until(lambda: _status(api, tid, "COMPLETED"), timeout=30)
        before = (await api.get(f"/api/v1/tasks/{tid}")).json()["result"]
    stack.signal("api", signal.SIGKILL)
    stack.api("api-restarted")
    await stack.wait_http(f"{stack.api_url}/api/v1/healthz")
    async with httpx.AsyncClient(base_url=stack.api_url) as api:
        after = (await api.get(f"/api/v1/tasks/{tid}")).json()
        again = await api.post("/api/v1/tasks", json={"type": "sha256", "payload": {"data": "persist"}},
                               headers={"Idempotency-Key": "restart-test"})
    assert after["status"] == "COMPLETED" and after["result"] == before
    assert again.status_code == 200 and again.json()["id"] == tid


async def _status(api, tid, status):
    return (await api.get(f"/api/v1/tasks/{tid}")).json()["status"] == status
