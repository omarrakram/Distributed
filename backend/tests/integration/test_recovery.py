"""Failure detection and recovery (heartbeats, leases, deadlines, restart grace)."""

import pytest

from dtq.broker.app import create_app
from tests.conftest import fast_broker_settings
from tests.helpers import running_app, submit, wait_until
from tests.integration.test_broker import TOKEN, claim, fenced, heartbeating, register


@pytest.fixture
async def broker(pool, database_url):
    async with running_app(create_app(fast_broker_settings(database_url)), TOKEN) as client:
        yield client


async def test_silent_worker_is_suspected_then_declared_dead_and_its_task_recovered(broker, pool):
    tid = await submit(pool, "delay", {"seconds": 1})
    wid = await register(broker)
    [a] = await claim(broker, wid)
    await broker.post(f"/v1/tasks/{tid}/start", json=fenced(wid, a))
    await wait_until(lambda: pool.fetchval("SELECT status = 'SUSPECT' FROM workers WHERE id=$1::uuid", wid),
                     message="SUSPECT")
    await wait_until(lambda: pool.fetchval("SELECT status = 'DEAD' FROM workers WHERE id=$1::uuid", wid),
                     message="DEAD")
    await wait_until(lambda: pool.fetchval("SELECT status = 'RETRY_WAIT' FROM tasks WHERE id=$1", tid))
    att = await pool.fetchrow("SELECT status, error_type FROM task_attempts WHERE task_id=$1", tid)
    assert (att["status"], att["error_type"]) == ("LOST", "WORKER_DEAD")
    r = await broker.post(f"/v1/workers/{wid}/heartbeat", json={"state": "active", "active": [], "free_slots": 1})
    assert r.status_code == 410  # the dead incarnation must re-register


async def test_false_suspicion_is_cleared_by_a_heartbeat(broker, pool):
    wid = await register(broker)
    await wait_until(lambda: pool.fetchval("SELECT status = 'SUSPECT' FROM workers WHERE id=$1::uuid", wid))
    r = await broker.post(f"/v1/workers/{wid}/heartbeat", json={"state": "active", "active": [], "free_slots": 1})
    assert r.json()["status"] == "ACTIVE"
    assert await pool.fetchval("SELECT count(*) FROM system_events WHERE event_type='worker.recovered'") == 1


async def test_unacknowledged_assignment_times_out(broker, pool):
    tid = await submit(pool, "delay", {"seconds": 1})
    wid = await register(broker)
    async with heartbeating(broker, wid):
        await claim(broker, wid)
        await wait_until(lambda: pool.fetchval("SELECT status = 'RETRY_WAIT' FROM tasks WHERE id=$1", tid))
    assert await pool.fetchval("SELECT error_type FROM task_attempts WHERE task_id=$1", tid) == "ASSIGN_ACK_TIMEOUT"


async def test_lease_expires_when_not_renewed_even_if_worker_heartbeats(broker, pool):
    tid = await submit(pool, "delay", {"seconds": 1})
    wid = await register(broker)
    async with heartbeating(broker, wid):
        [a] = await claim(broker, wid)
        await broker.post(f"/v1/tasks/{tid}/start", json=fenced(wid, a))
        await wait_until(lambda: pool.fetchval("SELECT status = 'RETRY_WAIT' FROM tasks WHERE id=$1", tid))
    assert await pool.fetchval("SELECT error_type FROM task_attempts WHERE task_id=$1", tid) == "LEASE_EXPIRED"


async def test_execution_deadline_is_enforced_by_the_broker(broker, pool):
    tid = await submit(pool, "delay", {"seconds": 30}, timeout_seconds=1)
    wid = await register(broker)
    async with heartbeating(broker, wid):
        [a] = await claim(broker, wid)
        await broker.post(f"/v1/tasks/{tid}/start", json=fenced(wid, a))

        async def renew_until_refused():
            r = await broker.post(f"/v1/tasks/{tid}/renew", json=fenced(wid, a))
            return r.status_code == 409 and r.json()["error"]["code"] == "deadline_exceeded"

        await wait_until(renew_until_refused, timeout=10)
        await wait_until(lambda: pool.fetchval("SELECT status = 'RETRY_WAIT' FROM tasks WHERE id=$1", tid))
    att = await pool.fetchrow("SELECT status, error_type FROM task_attempts WHERE task_id=$1", tid)
    assert (att["status"], att["error_type"]) == ("TIMED_OUT", "DEADLINE_EXCEEDED")


async def test_lost_attempts_exhaust_the_retry_budget(broker, pool):
    tid = await submit(pool, "delay", {"seconds": 1}, max_attempts=1)
    wid = await register(broker)
    [a] = await claim(broker, wid)
    await broker.post(f"/v1/tasks/{tid}/start", json=fenced(wid, a))
    await wait_until(lambda: pool.fetchval("SELECT status = 'FAILED' FROM tasks WHERE id=$1", tid))
    reason = await pool.fetchval("SELECT reason FROM task_transitions WHERE task_id=$1 AND to_status='FAILED'", tid)
    assert "retry limit exhausted" in reason


async def test_restart_grace_extends_in_flight_leases(pool, database_url):
    tid = await submit(pool, "delay", {"seconds": 1})
    worker = await pool.fetchval("INSERT INTO workers (name, host, capacity) VALUES ('w', 'h', 1) RETURNING id")
    await pool.execute("""UPDATE tasks SET status='ASSIGNED', attempt_count=1, current_attempt_id=gen_random_uuid(),
                          assigned_worker_id=$2, lease_expires_at=now() + interval '50 ms' WHERE id=$1""", tid, worker)
    async with running_app(create_app(fast_broker_settings(database_url, lease_duration_s=30.0)), TOKEN):
        await wait_until(lambda: pool.fetchval(
            "SELECT lease_expires_at > now() + interval '20 seconds' FROM tasks WHERE id=$1", tid), timeout=10)
        assert await pool.fetchval("SELECT count(*) FROM system_events WHERE event_type='recovery.leader_acquired'") == 1
