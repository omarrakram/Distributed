"""Metrics, analytics, events, system health/topology, benchmarks and admin helpers."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Header, Query

from dtq import __version__
from dtq.agent.client import AgentError
from dtq.api import analytics as analytics_mod
from dtq.api import metrics as metrics_mod
from dtq.api.deps import ApiState, get_state, require_admin, require_demo_admin
from dtq.api.schemas import BenchmarkRecord
from dtq.common.http import ServiceError, tokens_equal
from dtq.db import events_repo, workers_repo

router = APIRouter(prefix="/api/v1", tags=["observability"])


@router.get("/healthz")
async def healthz():
    return {"status": "ok"}


@router.get("/metrics")
async def get_metrics(namespace: str | None = None, st: ApiState = Depends(get_state)):
    return await metrics_mod.summary(st.pool, namespace)


@router.get("/metrics/timeseries")
async def get_timeseries(minutes: int = Query(30, ge=1, le=24 * 60), st: ApiState = Depends(get_state)):
    return await metrics_mod.timeseries(st.pool, minutes)


@router.get("/analytics")
async def get_analytics(minutes: int = Query(60, ge=1, le=7 * 24 * 60), namespace: str | None = None,
                        st: ApiState = Depends(get_state)):
    return await analytics_mod.analytics(st.pool, minutes, namespace)


@router.get("/events")
async def get_events(st: ApiState = Depends(get_state),
                     severity: list[str] | None = Query(None), component: list[str] | None = Query(None),
                     event_type: str | None = None, task_id: UUID | None = None, worker_id: UUID | None = None,
                     namespace: str | None = None, search: str | None = Query(None, max_length=200),
                     after_id: int | None = None, before_id: int | None = None,
                     limit: int = Query(200, ge=1, le=2000)):
    return await events_repo.query(
        st.pool, severities=[s.upper() for s in severity] if severity else None, components=component,
        event_type=event_type, task_id=task_id, worker_id=worker_id, namespace=namespace, search=search,
        after_id=after_id, before_id=before_id, limit=limit,
    )


async def _probe(st: ApiState, url: str) -> dict:
    started = time.perf_counter()
    try:
        r = await st.broker.get(url, timeout=3)
        ok = r.status_code == 200
        body = r.json() if ok else {}
        return {"ok": ok, "latency_ms": round((time.perf_counter() - started) * 1000, 1), **body}
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "error": str(exc) or type(exc).__name__}


async def system_health(st: ApiState) -> dict:
    started = time.perf_counter()
    try:
        await asyncio.wait_for(st.pool.fetchval("SELECT 1"), timeout=3)
        db = {"ok": True, "latency_ms": round((time.perf_counter() - started) * 1000, 1)}
    except Exception as exc:  # noqa: BLE001
        db = {"ok": False, "error": str(exc)}
    broker = await _probe(st, "/health")
    auto = None
    workers = []
    if db["ok"]:
        row = await st.pool.fetchrow(
            """SELECT c.mode, s.desired_workers, s.actual_workers, s.leader_id, s.last_decision,
                      EXTRACT(EPOCH FROM (now() - s.heartbeat_at))::float8 AS age, c.interval_seconds
                 FROM autoscaler_state s, autoscaler_config c""")
        age = row["age"]
        auto = {"ok": age is not None and age < max(15.0, 5 * row["interval_seconds"]),
                "heartbeat_age_s": None if age is None else round(age, 1), "mode": row["mode"],
                "desired_workers": row["desired_workers"], "actual_workers": row["actual_workers"],
                "leader_id": row["leader_id"], "last_decision": row["last_decision"]}
        workers = await workers_repo.list_workers(st.pool)
    invs = await st.agents.inventories() if st.agents else []
    agents = [{"url": i.url, "ok": i.ok, "agent_id": i.agent_id, "backend": i.backend,
               "managed": len(i.live), "error": i.error} for i in invs]
    live = [w for w in workers if w["status"] in ("ACTIVE", "SUSPECT", "DRAINING")]
    counts = {s: sum(1 for w in workers if w["status"] == s) for s in ("ACTIVE", "SUSPECT", "DRAINING", "DEAD")}
    components = {
        "api": {"ok": True, "version": __version__, "demo_mode": st.settings.demo_mode},
        "database": db, "broker": broker, "autoscaler": auto or {"ok": False},
        "agents": agents, "workers": {"ok": counts["ACTIVE"] > 0, "live": len(live), **counts},
    }
    if not db["ok"] or not broker.get("ok"):
        overall = "down"
    elif (not components["autoscaler"]["ok"] or any(not a["ok"] for a in agents) or counts["ACTIVE"] == 0
          or counts["SUSPECT"] > 0):
        overall = "degraded"
    else:
        overall = "healthy"
    return {"status": overall, "checked_at": datetime.now().astimezone(), "components": components}


@router.get("/system/health")
async def get_system_health(st: ApiState = Depends(get_state)):
    return await system_health(st)


@router.get("/system/topology")
async def topology(st: ApiState = Depends(get_state)):
    health = await system_health(st)
    workers = await workers_repo.list_workers(st.pool)
    recent = await st.pool.fetch(
        """SELECT a.worker_id, count(*) FILTER (WHERE a.status = 'SUCCEEDED') AS completed_5m,
                  count(*) AS attempts_5m
             FROM task_attempts a WHERE a.assigned_at > now() - interval '5 minutes' GROUP BY a.worker_id""")
    per_worker = {r["worker_id"]: dict(r) for r in recent}
    broker_stats = {}
    try:
        r = await st.broker.get("/v1/stats", timeout=3)
        if r.status_code == 200:
            broker_stats = r.json()
    except httpx.HTTPError:
        pass
    queue = await st.pool.fetchrow(
        """SELECT count(*) FILTER (WHERE status = 'PENDING') AS pending,
                  count(*) FILTER (WHERE status = 'RETRY_WAIT') AS retry_wait,
                  count(*) FILTER (WHERE status IN ('ASSIGNED', 'RUNNING')) AS in_flight
             FROM tasks WHERE status IN ('PENDING', 'RETRY_WAIT', 'ASSIGNED', 'RUNNING')""")
    nodes = [
        {"id": "client", "kind": "client", "label": "Clients / Dashboard",
         "ok": True, "detail": {"websocket_clients": len(st.hub.clients) if st.hub else 0}},
        {"id": "api", "kind": "api", "label": "API service", "ok": True, "detail": health["components"]["api"]},
        {"id": "broker", "kind": "broker", "label": "Task broker", "ok": health["components"]["broker"].get("ok", False),
         "detail": {**health["components"]["broker"], "queue": dict(queue),
                    "waiting_workers": broker_stats.get("waiting_workers"),
                    "dispatcher": broker_stats.get("dispatcher"), "recovery": broker_stats.get("recovery"),
                    "rejections": broker_stats.get("rejections")}},
        {"id": "database", "kind": "database", "label": "PostgreSQL", "ok": health["components"]["database"]["ok"],
         "detail": health["components"]["database"]},
        {"id": "autoscaler", "kind": "autoscaler", "label": "Autoscaler",
         "ok": health["components"]["autoscaler"].get("ok", False), "detail": health["components"]["autoscaler"]},
    ]
    for a in health["components"]["agents"]:
        nodes.append({"id": f"agent:{a['agent_id'] or a['url']}", "kind": "agent", "label": f"Agent {a['agent_id'] or ''}",
                      "ok": a["ok"], "detail": a})
    for w in workers:
        if w["status"] in ("STOPPED",):
            continue
        nodes.append({"id": f"worker:{w['id']}", "kind": "worker", "label": w["name"], "ok": w["status"] == "ACTIVE",
                      "status": w["status"], "detail": {
                          "capacity": w["capacity"], "active_tasks": w["active_tasks"],
                          "current_tasks": w["current_tasks"], "heartbeat_age_s": w["heartbeat_age_s"],
                          "agent_id": w["agent_id"], "host": w["host"],
                          **{k: v for k, v in per_worker.get(w["id"], {}).items() if k != "worker_id"}}})
    edges = [
        {"from": "client", "to": "api", "label": "HTTP + WebSocket"},
        {"from": "api", "to": "database", "label": "SQL (submit, query)"},
        {"from": "broker", "to": "database", "label": "SQL (SKIP LOCKED, fenced updates)"},
        {"from": "autoscaler", "to": "database", "label": "SQL (metrics, decisions)"},
        {"from": "autoscaler", "to": "broker", "label": "HTTP drain"},
    ]
    for a in health["components"]["agents"]:
        edges.append({"from": "autoscaler", "to": f"agent:{a['agent_id'] or a['url']}", "label": "HTTP start/stop"})
    for w in workers:
        if w["status"] != "STOPPED":
            edges.append({"from": f"worker:{w['id']}", "to": "broker", "label": "claim / heartbeat / complete",
                          "active": w["active_tasks"] > 0})
    return {"status": health["status"], "nodes": nodes, "edges": edges}


@router.get("/system/info")
async def info(st: ApiState = Depends(get_state)):
    s = st.settings
    return {"version": __version__, "demo_mode": s.demo_mode, "admin_required": True,
            "broker_url": s.broker_url, "agents": s.agent_url_list, "max_batch": s.max_batch}


@router.post("/admin/verify")
async def verify(x_admin_token: str | None = Header(default=None), st: ApiState = Depends(get_state)):
    if not tokens_equal(x_admin_token, st.settings.admin_token):
        raise ServiceError(401, "admin_required", "invalid admin token")
    return {"ok": True, "demo_mode": st.settings.demo_mode}


@router.post("/system/services/{service}/restart", dependencies=[Depends(require_demo_admin)])
async def restart_service(service: str, st: ApiState = Depends(get_state)):
    invs = [i for i in await st.agents.inventories() if i.ok and i.backend == "docker"]
    if not invs:
        raise ServiceError(409, "unsupported", "service restarts need a docker-backed agent")
    try:
        await st.agents.restart_service(invs[0].url, service)
    except AgentError as exc:
        raise ServiceError(exc.status if exc.status < 500 else 502, "restart_failed", str(exc)) from None
    await events_repo.emit(st.pool, "WARNING", "fault-injection", "service.restart",
                           f"Restart of service '{service}' requested from the dashboard")
    return {"service": service, "status": "restarting"}


@router.get("/benchmarks")
async def list_benchmarks(experiment: str | None = None, st: ApiState = Depends(get_state)):
    rows = await st.pool.fetch(
        "SELECT * FROM benchmark_runs WHERE ($1::text IS NULL OR experiment = $1) ORDER BY experiment, started_at",
        experiment,
    )
    return [dict(r) for r in rows]


@router.post("/benchmarks", status_code=201, dependencies=[Depends(require_admin)])
async def record_benchmark(body: BenchmarkRecord, st: ApiState = Depends(get_state)):
    row = await st.pool.fetchrow(
        """INSERT INTO benchmark_runs (experiment, label, trial, started_at, finished_at, status, config, metrics,
                                       environment)
           VALUES ($1, $2, $3, $4::timestamptz, $5::timestamptz, $6, $7, $8, $9) RETURNING id""",
        body.experiment, body.label, body.trial, datetime.fromisoformat(body.started_at),
        datetime.fromisoformat(body.finished_at) if body.finished_at else None, body.status, body.config,
        body.metrics, body.environment,
    )
    return {"id": row["id"]}
