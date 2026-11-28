"""Worker failures with real processes: SIGKILL, SIGSTOP, network partitions, timeouts, graceful drain."""

from __future__ import annotations

import asyncio
import signal

import pytest

from tests.helpers import submit, wait_until
from tests.system.conftest import TcpProxy, owner_of, wait_workers, worker_row

pytestmark = pytest.mark.system


async def test_sigkill_worker_mid_task_is_recovered_by_another_worker(stack, pool):
    stack.broker()
    await stack.wait_http(f"{stack.broker_url}/health")
    stack.worker("victim")
    stack.worker("survivor")
    await wait_workers(pool, 2)
    task_ids = [await submit(pool, "delay", {"seconds": 4}) for _ in range(2)]
    owner = await owner_of(pool, task_ids[0])
    stack.signal(owner["name"], signal.SIGKILL)
    await wait_until(lambda: pool.fetchval("SELECT bool_and(status='COMPLETED') FROM tasks"), timeout=40,
                     message="recovery and completion")
    attempts = await pool.fetch(
        """SELECT a.attempt_no, a.status, a.error_type, w.name FROM task_attempts a JOIN workers w ON w.id=a.worker_id
            WHERE a.task_id=$1 ORDER BY a.attempt_no""", task_ids[0])
    assert attempts[0]["name"] == owner["name"] and attempts[0]["status"] == "LOST"
    assert attempts[0]["error_type"] in ("WORKER_DEAD", "LEASE_EXPIRED")
    assert attempts[-1]["status"] == "SUCCEEDED" and attempts[-1]["name"] != owner["name"]
    assert (await worker_row(pool, owner["name"]))["status"] == "DEAD"


async def test_frozen_worker_cannot_overwrite_the_committed_result(stack, pool):
    stack.broker()
    await stack.wait_http(f"{stack.broker_url}/health")
    stack.worker("a")
    stack.worker("b")
    await wait_workers(pool, 2)
    tid = await submit(pool, "delay", {"seconds": 3})
    owner = await owner_of(pool, tid)
    stack.signal(owner["name"], signal.SIGSTOP)  # unresponsive: no heartbeats, no renewals
    await wait_until(lambda: pool.fetchval("SELECT status='COMPLETED' FROM tasks WHERE id=$1", tid), timeout=30)
    committed = await pool.fetchrow(
        "SELECT t.result, w.name FROM tasks t JOIN workers w ON w.id=t.assigned_worker_id WHERE t.id=$1", tid)
    assert committed["name"] != owner["name"]
    stack.signal(owner["name"], signal.SIGCONT)  # it wakes up still believing it owns the task
    await wait_until(lambda: pool.fetchval(
        "SELECT count(*) > 0 FROM system_events WHERE task_id=$1 AND event_type LIKE 'task.stale_%'", tid),
        timeout=20, message="stale message rejection")
    assert await pool.fetchval("SELECT result FROM tasks WHERE id=$1", tid) == committed["result"]
    # the revived process re-registers as a new incarnation
    await wait_until(lambda: pool.fetchval("SELECT count(*) = 2 FROM workers WHERE name=$1", owner["name"]),
                     timeout=20, message="re-registration")


async def test_network_partitions_short_and_long(stack, pool):
    stack.broker()
    await stack.wait_http(f"{stack.broker_url}/health")
    proxy = TcpProxy(stack.broker_port)
    await proxy.start()
    try:
        stack.worker("remote", broker_url=f"http://127.0.0.1:{proxy.port}")
        await wait_workers(pool, 1)
        # short partition (< suspect timeout): nothing is reassigned
        t1 = await submit(pool, "delay", {"seconds": 3})
        await owner_of(pool, t1)
        proxy.block()
        await asyncio.sleep(1.0)
        proxy.unblock()
        await wait_until(lambda: pool.fetchval("SELECT status='COMPLETED' FROM tasks WHERE id=$1", t1), timeout=30)
        assert await pool.fetchval("SELECT attempt_count FROM tasks WHERE id=$1", t1) == 1
        # long partition (> dead timeout and lease): the task moves to a directly connected worker
        t2 = await submit(pool, "delay", {"seconds": 6})
        assert (await owner_of(pool, t2))["name"] == "remote"  # the only worker so far
        stack.worker("local")
        await wait_workers(pool, 2)
        proxy.block()
        await wait_until(lambda: pool.fetchval("SELECT status='COMPLETED' FROM tasks WHERE id=$1", t2), timeout=40)
        final = await pool.fetchval(
            "SELECT w.name FROM tasks t JOIN workers w ON w.id=t.assigned_worker_id WHERE t.id=$1", t2)
        assert final == "local"
        proxy.unblock()
        await wait_until(lambda: pool.fetchval("SELECT count(*) = 2 FROM workers WHERE name='remote'"), timeout=30,
                         message="partitioned worker to re-register after healing")
        assert (await pool.fetchrow("SELECT status FROM tasks WHERE id=$1", t2))["status"] == "COMPLETED"
    finally:
        await proxy.close()


async def test_execution_timeout_terminates_handler_and_retries(stack, pool):
    stack.broker()
    await stack.wait_http(f"{stack.broker_url}/health")
    stack.worker("w")
    await wait_workers(pool, 1)
    tid = await submit(pool, "matrix_multiply", {"size": 300}, timeout_seconds=1, max_attempts=2)
    await wait_until(lambda: pool.fetchval("SELECT status='FAILED' FROM tasks WHERE id=$1", tid), timeout=40)
    rows = await pool.fetch("SELECT status, error_type, duration_ms FROM task_attempts WHERE task_id=$1 ORDER BY attempt_no", tid)
    assert [(r["status"], r["error_type"]) for r in rows] == [("TIMED_OUT", "TIMEOUT")] * 2
    assert all(900 <= r["duration_ms"] < 4000 for r in rows)


async def test_sigterm_drains_gracefully_without_losing_the_running_task(stack, pool):
    stack.broker()
    await stack.wait_http(f"{stack.broker_url}/health")
    proc = stack.worker("drainer", DTQ_GRACEFUL_TIMEOUT_S="10")
    await wait_workers(pool, 1)
    tid = await submit(pool, "delay", {"seconds": 2})
    await owner_of(pool, tid)
    stack.signal("drainer", signal.SIGTERM, group=False)
    await asyncio.to_thread(proc.wait, 20)
    assert proc.returncode == 0
    row = await pool.fetchrow("SELECT status, attempt_count FROM tasks WHERE id=$1", tid)
    assert (row["status"], row["attempt_count"]) == ("COMPLETED", 1)
    w = await worker_row(pool, "drainer")
    assert (w["status"], w["stop_reason"]) == ("STOPPED", "graceful shutdown")
