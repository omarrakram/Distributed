"""Public API integration tests (in-process API app, real PostgreSQL; broker/agents intentionally absent)."""

import uuid

import pytest

from dtq.api.app import create_app
from dtq.db import events_repo
from tests.conftest import api_settings
from tests.helpers import running_app, submit

ADMIN = {"X-Admin-Token": "dev-admin-token"}


@pytest.fixture
async def api(pool, database_url):
    async with running_app(create_app(api_settings(database_url))) as client:
        yield client


async def test_task_types_are_described(api):
    types = (await api.get("/api/v1/task-types")).json()
    assert len(types) == 7 and all("schema" in t and "example" in t for t in types)


async def test_submission_validation_errors(api):
    r = await api.post("/api/v1/tasks", json={"type": "eval", "payload": {}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unknown_task_type"
    r = await api.post("/api/v1/tasks", json={"type": "matrix_multiply", "payload": {"size": 10_000}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_payload"
    assert r.json()["error"]["details"][0]["loc"][:2] == ["payload", "size"]
    r = await api.post("/api/v1/tasks", json={"type": "delay", "payload": {}, "unexpected": 1})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    r = await api.post("/api/v1/tasks", json={"type": "delay", "max_attempts": 50})
    assert r.status_code == 422


async def test_submit_and_read_back(api):
    r = await api.post("/api/v1/tasks", json={"type": "sha256", "payload": {"data": "abc"}, "priority": 3})
    assert r.status_code == 201
    task = r.json()
    assert task["status"] == "PENDING" and task["priority"] == 3 and task["payload"]["iterations"] == 100_000
    detail = (await api.get(f"/api/v1/tasks/{task['id']}")).json()
    assert detail["transitions"][0]["to_status"] == "PENDING" and detail["attempts"] == []
    assert (await api.get(f"/api/v1/tasks/{uuid.uuid4()}")).status_code == 404


async def test_idempotency_key_header_and_body(api):
    body = {"type": "delay", "payload": {"seconds": 1}}
    first = await api.post("/api/v1/tasks", json=body, headers={"Idempotency-Key": "order-7"})
    replay = await api.post("/api/v1/tasks", json=body, headers={"Idempotency-Key": "order-7"})
    assert first.status_code == 201 and replay.status_code == 200
    assert replay.headers["Idempotent-Replayed"] == "true" and replay.json()["id"] == first.json()["id"]
    via_body = await api.post("/api/v1/tasks", json=body | {"idempotency_key": "order-7"})
    assert via_body.json()["id"] == first.json()["id"]
    conflict = await api.post("/api/v1/tasks", json={"type": "delay", "payload": {"seconds": 2}},
                              headers={"Idempotency-Key": "order-7"})
    assert conflict.status_code == 409 and conflict.json()["error"]["details"]["task_id"] == first.json()["id"]


async def test_batch_submission_and_summary(api, pool):
    r = await api.post("/api/v1/tasks/batch", json={"template": {"type": "matrix_multiply", "payload": {"size": 5}},
                                                    "count": 4, "vary_seed": True, "namespace": "bench"})
    assert r.status_code == 201 and r.json()["count"] == 4
    seeds = sorted(row["payload"]["seed"] for row in await pool.fetch("SELECT payload FROM tasks"))
    assert seeds == [42, 43, 44, 45]
    summary = (await api.get(f"/api/v1/batches/{r.json()['batch_id']}", params={"include_tasks": True})).json()
    assert summary["total"] == 4 and len(summary["tasks"]) == 4 and summary["done"] is False
    bad = await api.post("/api/v1/tasks/batch", json={"tasks": [{"type": "delay"}, {"type": "nope"}]})
    assert bad.status_code == 422 and "task #1" in bad.json()["error"]["message"]
    assert await pool.fetchval("SELECT count(*) FROM tasks") == 4  # nothing from the rejected batch


async def test_listing_filters_and_pagination(api, pool):
    for _ in range(3):
        await submit(pool, "delay", {"seconds": 1})
    tid = await submit(pool, "sha256", {"data": "q"}, namespace="demo")
    page = (await api.get("/api/v1/tasks", params={"limit": 2})).json()
    assert page["total"] == 4 and len(page["items"]) == 2
    assert (await api.get("/api/v1/tasks", params={"type": "sha256"})).json()["total"] == 1
    assert (await api.get("/api/v1/tasks", params={"namespace": "demo"})).json()["items"][0]["id"] == str(tid)
    assert (await api.get("/api/v1/tasks", params={"q": str(tid)[:8]})).json()["total"] == 1
    assert (await api.get("/api/v1/tasks", params={"status": ["COMPLETED"]})).json()["total"] == 0
    assert (await api.get("/api/v1/tasks", params={"status": ["BOGUS"]})).status_code == 422


async def test_metrics_and_events(api, pool):
    await submit(pool, "delay", {"seconds": 1})
    m = (await api.get("/api/v1/metrics")).json()
    assert m["submitted"] == 1 and m["pending"] == 1 and m["queue_depth"] == 1 and "workers" in m
    await events_repo.emit(pool, "ERROR", "worker", "worker.custom", "something broke")
    errs = (await api.get("/api/v1/events", params={"severity": ["error"]})).json()
    assert [e["event_type"] for e in errs] == ["worker.custom"]
    first_id = errs[0]["id"]
    assert (await api.get("/api/v1/events", params={"event_type": "task.*"})).json()[0]["event_type"] == "task.submitted"
    assert (await api.get("/api/v1/events", params={"after_id": first_id})).json() == []
    assert (await api.get("/api/v1/analytics", params={"minutes": 5})).status_code == 200


async def test_scaling_controls_require_admin_and_are_validated(api, pool):
    assert (await api.put("/api/v1/scaling/config", json={"cooldown_seconds": 5})).status_code == 401
    r = await api.put("/api/v1/scaling/config", json={"min_workers": 9, "max_workers": 4}, headers=ADMIN)
    assert r.status_code == 422
    r = await api.put("/api/v1/scaling/config", json={"scale_down_utilization": 0.9}, headers=ADMIN)
    assert r.status_code == 422
    r = await api.put("/api/v1/scaling/config", json={"cooldown_seconds": 5}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["cooldown_seconds"] == 5
    r = await api.post("/api/v1/scaling/target", json={"target": 5}, headers=ADMIN)
    assert (r.json()["mode"], r.json()["manual_target"]) == ("manual", 5)
    r = await api.post("/api/v1/scaling/target", json={"delta": -2}, headers=ADMIN)
    assert r.json()["manual_target"] == 3
    assert (await api.post("/api/v1/scaling/mode", json={"mode": "auto"}, headers=ADMIN)).json()["mode"] == "auto"
    actions = [d["action"] for d in (await api.get("/api/v1/scaling/decisions")).json()]
    assert {"config_change", "manual_target", "mode_change"} <= set(actions)


async def test_worker_controls(api, pool):
    wid = await pool.fetchval("INSERT INTO workers (name, host, capacity) VALUES ('w', 'h', 2) RETURNING id")
    assert (await api.post(f"/api/v1/workers/{wid}/drain")).status_code == 401
    r = await api.post(f"/api/v1/workers/{wid}/drain", headers=ADMIN)
    assert r.status_code == 202
    assert await pool.fetchval("SELECT command FROM control_commands") == "drain_worker"
    r = await api.post(f"/api/v1/workers/{wid}/kill", headers=ADMIN)  # no reachable agent manages it
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_managed"
    workers = (await api.get("/api/v1/workers")).json()
    assert workers[0]["health"] == "HEALTHY" and workers[0]["managed"] is False


async def test_system_views_degrade_gracefully(api):
    health = (await api.get("/api/v1/system/health")).json()
    assert health["status"] == "down" and health["components"]["database"]["ok"]
    assert health["components"]["broker"]["ok"] is False
    kinds = {n["kind"] for n in (await api.get("/api/v1/system/topology")).json()["nodes"]}
    assert {"api", "broker", "database", "autoscaler"} <= kinds


async def test_demo_controls_are_gated_and_reset_is_scoped(api, pool):
    assert (await api.post("/api/v1/demo/scenarios/A/run")).status_code == 401
    assert (await api.post("/api/v1/demo/scenarios/Z/run", headers=ADMIN)).status_code == 404
    keep = await submit(pool, "delay", {"seconds": 1})
    await submit(pool, "delay", {"seconds": 1}, namespace="demo")
    r = await api.post("/api/v1/demo/reset", headers=ADMIN)
    assert r.json()["tasks_deleted"] == 1
    assert [row["id"] for row in await pool.fetch("SELECT id FROM tasks")] == [keep]
    assert len((await api.get("/api/v1/demo/scenarios")).json()["scenarios"]) == 7


async def test_demo_mode_disabled_blocks_fault_injection(pool, database_url):
    async with running_app(create_app(api_settings(database_url, demo_mode=False))) as api:
        r = await api.post("/api/v1/demo/reset", headers=ADMIN)
        assert r.status_code == 403 and r.json()["error"]["code"] == "demo_mode_disabled"
        wid = await pool.fetchval("INSERT INTO workers (name, host, capacity) VALUES ('w', 'h', 2) RETURNING id")
        assert (await api.post(f"/api/v1/workers/{wid}/kill", headers=ADMIN)).status_code == 403


async def test_benchmark_records_and_body_limit(api):
    rec = {"experiment": "A", "label": "1 worker", "started_at": "2026-01-01T00:00:00+00:00",
           "config": {"workers": 1}, "metrics": {"throughput_per_s": 1.5}}
    assert (await api.post("/api/v1/benchmarks", json=rec)).status_code == 401
    assert (await api.post("/api/v1/benchmarks", json=rec, headers=ADMIN)).status_code == 201
    assert (await api.get("/api/v1/benchmarks")).json()[0]["metrics"]["throughput_per_s"] == 1.5
    big = await api.post("/api/v1/tasks", content=b"x" * (9 * 1024 * 1024), headers={"Content-Type": "application/json"})
    assert big.status_code == 413
