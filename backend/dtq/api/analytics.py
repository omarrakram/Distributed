"""Performance analytics computed from persisted task, attempt and sample records."""

from __future__ import annotations

from typing import Any

import asyncpg


def _clean(rows) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        d = dict(r)
        for k, v in d.items():
            if isinstance(v, float):
                d[k] = round(v, 2)
        out.append(d)
    return out


async def analytics(conn: asyncpg.Connection | asyncpg.Pool, minutes: int = 60,
                    namespace: str | None = None) -> dict[str, Any]:
    ns_clause = "AND t.namespace = $2" if namespace else ""
    args: list[Any] = [minutes] + ([namespace] if namespace else [])

    per_minute = await conn.fetch(
        f"""WITH buckets AS (
              SELECT generate_series(date_trunc('minute', now() - make_interval(mins => $1)),
                                     date_trunc('minute', now()), interval '1 minute') AS bucket)
            SELECT b.bucket,
                   (SELECT count(*) FROM tasks t WHERE date_trunc('minute', t.created_at) = b.bucket {ns_clause})
                       AS submitted,
                   count(t.id) FILTER (WHERE t.status = 'COMPLETED') AS completed,
                   (SELECT count(*) FROM tasks t WHERE date_trunc('minute', t.failed_at) = b.bucket {ns_clause})
                       AS failed,
                   avg(EXTRACT(EPOCH FROM (t.completed_at - t.created_at))::float8 * 1000) AS avg_latency_ms,
                   percentile_cont(0.95) WITHIN GROUP (
                       ORDER BY EXTRACT(EPOCH FROM (t.completed_at - t.created_at))::float8 * 1000) AS p95_latency_ms,
                   avg(EXTRACT(EPOCH FROM (t.first_assigned_at - t.created_at))::float8 * 1000) AS avg_queue_wait_ms,
                   avg(EXTRACT(EPOCH FROM (t.completed_at - t.started_at))::float8 * 1000) AS avg_execution_ms
              FROM buckets b
              LEFT JOIN tasks t ON date_trunc('minute', t.completed_at) = b.bucket {ns_clause}
             GROUP BY b.bucket ORDER BY b.bucket""",
        *args,
    )
    per_type = await conn.fetch(
        f"""SELECT t.type,
                   count(*) AS total,
                   count(*) FILTER (WHERE t.status = 'COMPLETED') AS completed,
                   count(*) FILTER (WHERE t.status = 'FAILED') AS failed,
                   count(*) FILTER (WHERE t.attempt_count > 1) AS retried,
                   avg(EXTRACT(EPOCH FROM (t.completed_at - t.started_at))::float8 * 1000) AS avg_execution_ms,
                   percentile_cont(0.5) WITHIN GROUP (
                       ORDER BY EXTRACT(EPOCH FROM (t.completed_at - t.started_at))::float8 * 1000) AS p50_execution_ms,
                   percentile_cont(0.95) WITHIN GROUP (
                       ORDER BY EXTRACT(EPOCH FROM (t.completed_at - t.started_at))::float8 * 1000) AS p95_execution_ms,
                   avg(EXTRACT(EPOCH FROM (t.first_assigned_at - t.created_at))::float8 * 1000) AS avg_queue_wait_ms
              FROM tasks t
             WHERE t.created_at > now() - make_interval(mins => $1) {ns_clause}
             GROUP BY t.type ORDER BY t.type""",
        *args,
    )
    attempts = await conn.fetch(
        f"""SELECT a.status, coalesce(a.error_type, '-') AS error_type, count(*) AS n
              FROM task_attempts a JOIN tasks t ON t.id = a.task_id
             WHERE a.assigned_at > now() - make_interval(mins => $1) {ns_clause}
             GROUP BY 1, 2 ORDER BY n DESC""",
        *args,
    )
    attempt_hist = await conn.fetch(
        f"""SELECT t.attempt_count AS attempts, count(*) AS tasks FROM tasks t
             WHERE t.status IN ('COMPLETED', 'FAILED') AND t.created_at > now() - make_interval(mins => $1) {ns_clause}
             GROUP BY 1 ORDER BY 1""",
        *args,
    )
    recovery = await conn.fetch(
        f"""SELECT r.task_id, r.failed_attempt_no, r.failed_status, r.error_type, r.detection_ms, r.recovery_ms,
                   fw.name AS failed_worker, nw.name AS next_worker, r.detected_at
              FROM recovery_delays r
              JOIN tasks t ON t.id = r.task_id
              LEFT JOIN workers fw ON fw.id = r.failed_worker_id
              LEFT JOIN workers nw ON nw.id = r.next_worker_id
             WHERE r.detected_at > now() - make_interval(mins => $1) {ns_clause}
               AND r.error_type IN ('WORKER_DEAD', 'LEASE_EXPIRED', 'ASSIGN_ACK_TIMEOUT', 'DEADLINE_EXCEEDED')
             ORDER BY r.detected_at DESC LIMIT 200""",
        *args,
    )
    workers = await conn.fetch(
        f"""SELECT w.id, w.name, w.capacity, w.status,
                   count(a.id) AS attempts,
                   count(a.id) FILTER (WHERE a.status = 'SUCCEEDED') AS succeeded,
                   coalesce(sum(EXTRACT(EPOCH FROM (coalesce(a.finished_at, now())
                            - greatest(a.started_at, now() - make_interval(mins => $1))))::float8)
                            FILTER (WHERE a.started_at IS NOT NULL), 0) AS busy_seconds,
                   EXTRACT(EPOCH FROM (coalesce(w.stopped_at, now())
                            - greatest(w.registered_at, now() - make_interval(mins => $1))))::float8 AS alive_seconds
              FROM workers w
              LEFT JOIN task_attempts a ON a.worker_id = w.id
                   AND coalesce(a.finished_at, now()) > now() - make_interval(mins => $1)
              LEFT JOIN tasks t ON t.id = a.task_id
             WHERE coalesce(w.stopped_at, now()) > now() - make_interval(mins => $1)
               {"AND (t.id IS NULL OR t.namespace = $2)" if namespace else ""}
             GROUP BY w.id ORDER BY w.registered_at""",
        *args,
    )
    worker_rows = []
    for w in workers:
        d = dict(w)
        alive = max(1e-9, float(d["alive_seconds"] or 0))
        d["utilization"] = round(min(1.0, float(d["busy_seconds"]) / (alive * d["capacity"])), 3)
        d["busy_seconds"] = round(float(d["busy_seconds"]), 1)
        d["alive_seconds"] = round(alive, 1)
        worker_rows.append(d)
    totals = await conn.fetchrow(
        f"""SELECT count(*) FILTER (WHERE t.status = 'COMPLETED') AS completed,
                   count(*) FILTER (WHERE t.status = 'FAILED') AS failed,
                   count(*) FILTER (WHERE t.attempt_count > 1) AS retried,
                   coalesce(sum(greatest(t.attempt_count - 1, 0)), 0) AS retries
              FROM tasks t WHERE t.created_at > now() - make_interval(mins => $1) {ns_clause}""",
        *args,
    )
    finished = totals["completed"] + totals["failed"]
    benchmarks = await conn.fetch(
        "SELECT experiment, label, trial, started_at, finished_at, config, metrics FROM benchmark_runs "
        "ORDER BY experiment, started_at"
    )
    return {
        "window_minutes": minutes,
        "namespace": namespace,
        "per_minute": _clean(per_minute),
        "per_type": _clean(per_type),
        "attempt_outcomes": _clean(attempts),
        "attempts_histogram": _clean(attempt_hist),
        "recovery": _clean(recovery),
        "workers": worker_rows,
        "totals": dict(totals) | {
            "completion_rate": round(totals["completed"] / finished, 4) if finished else None},
        "benchmarks": [dict(b) for b in benchmarks],
    }
