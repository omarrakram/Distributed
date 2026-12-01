"""Autoscaler + agent start and stop real worker processes."""

from __future__ import annotations

import os

import httpx
import pytest

from tests.helpers import submit, wait_until
from tests.system.conftest import wait_workers

pytestmark = pytest.mark.system


async def test_autoscaler_starts_and_stops_real_worker_processes(stack, pool):
    await pool.execute("""UPDATE autoscaler_config SET min_workers=2, max_workers=5, scale_up_sustain_seconds=1,
                          cooldown_seconds=2, scale_down_sustain_seconds=3, interval_seconds=0.5, worker_capacity=1,
                          graceful_timeout_seconds=5""")
    stack.broker()
    stack.agent()
    await stack.wait_http(f"{stack.broker_url}/health")
    await stack.wait_http(f"{stack.agent_url}/health")
    stack.autoscaler()
    await wait_workers(pool, 2)
    for _ in range(30):
        await submit(pool, "delay", {"seconds": 1})
    await wait_workers(pool, 4, timeout=40)
    async with httpx.AsyncClient(headers={"X-Agent-Token": "dev-agent-token"}) as c:
        inv = (await c.get(f"{stack.agent_url}/v1/workers")).json()["workers"]
    pids = [int(w["handle"]) for w in inv if w["state"] == "running"]
    assert len(pids) >= 4
    for pid in pids:
        os.kill(pid, 0)  # real, live OS processes
    await wait_until(lambda: pool.fetchval("SELECT bool_and(status='COMPLETED') FROM tasks"), timeout=60)
    await wait_until(lambda: pool.fetchval(
        "SELECT count(*) = 2 FROM workers WHERE status IN ('ACTIVE','SUSPECT','DRAINING')"), timeout=60,
        message="scale down to min_workers")
    actions = {r["action"] for r in await pool.fetch("SELECT action FROM scaling_decisions")}
    assert {"scale_up", "scale_down"} <= actions
    assert await pool.fetchval("SELECT count(*) FROM tasks WHERE status='FAILED'") == 0
    assert await pool.fetchval("SELECT count(*) FROM workers WHERE status='STOPPED'") >= 2
