"""Overview metrics derived from task and worker records (never synthesised)."""

from __future__ import annotations

from typing import Any

import asyncpg

from dtq.autoscaler.store import collect_metrics


async def summary(conn: asyncpg.Connection | asyncpg.Pool, namespace: str | None = None) -> dict[str, Any]:
    where, args = ("WHERE namespace = $1", [namespace]) if namespace else ("", [])
    row = await conn.fetchrow(
        f"""SELECT
              count(*) AS submitted,
              count(*) FILTER (WHERE status = 'PENDING')    AS pending,
              count(*) FILTER (WHERE status = 'ASSIGNED')   AS assigned,
              count(*) FILTER (WHERE status = 'RUNNING')    AS running,
              count(*) FILTER (WHERE status = 'RETRY_WAIT') AS retry_wait,
              count(*) FILTER (WHERE status = 'COMPLETED')  AS completed,
              count(*) FILTER (WHERE status = 'FAILED')     AS failed,
              count(*) FILTER (WHERE attempt_count > 1)     AS retried,
              coalesce(sum(greatest(attempt_count - 1, 0)), 0) AS retries,
              count(*) FILTER (WHERE completed_at > now() - interval '60 seconds')  AS completed_1m,
              count(*) FILTER (WHERE completed_at > now() - interval '300 seconds') AS completed_5m,
              avg(EXTRACT(EPOCH FROM (completed_at - started_at))::float8 * 1000)
                  FILTER (WHERE status = 'COMPLETED') AS avg_execution_ms,
              avg(EXTRACT(EPOCH FROM (first_assigned_at - created_at))::float8 * 1000)
                  FILTER (WHERE first_assigned_at IS NOT NULL) AS avg_queue_wait_ms,
              avg(EXTRACT(EPOCH FROM (completed_at - started_at))::float8 * 1000)
                  FILTER (WHERE completed_at > now() - interval '300 seconds') AS avg_execution_ms_5m,
              avg(EXTRACT(EPOCH FROM (first_assigned_at - created_at))::float8 * 1000)
                  FILTER (WHERE first_assigned_at > now() - interval '300 seconds') AS avg_queue_wait_ms_5m,
              percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (completed_at - created_at))::float8 * 1000)
                  FILTER (WHERE status = 'COMPLETED') AS p50_latency_ms,
              percentile_cont(0.95) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (completed_at - created_at))::float8 * 1000)
                  FILTER (WHERE status = 'COMPLETED') AS p95_latency_ms,
              min(created_at) AS first_submitted_at,
              max(completed_at) AS last_completed_at
            FROM tasks {where}""",
        *args,
    )
    out = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in dict(row).items()}
    out["throughput_per_s_1m"] = round(row["completed_1m"] / 60.0, 3)
    out["throughput_per_min_5m"] = round(row["completed_5m"] / 5.0, 2)
    m, _ = await collect_metrics(conn)
    out["queue_depth"] = m.queue_depth
    out["workers"] = {"live": m.live_workers, "busy": m.busy_workers, "idle": m.idle_workers,
                      "total_slots": m.total_slots, "busy_slots": m.busy_slots,
                      "utilization": round(m.utilization, 3)}
    worker_states = await conn.fetch("SELECT status, count(*) AS n FROM workers GROUP BY status")
    out["worker_states"] = {r["status"]: r["n"] for r in worker_states}
    out["namespace"] = namespace
    return out


async def timeseries(conn: asyncpg.Connection | asyncpg.Pool, minutes: int = 30) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """SELECT * FROM metrics_samples WHERE ts > now() - make_interval(mins => $1) ORDER BY ts""", minutes
    )
    out = []
    prev = None
    for r in rows:
        d = dict(r)
        # throughput between consecutive samples (tasks/s), derived from the completed counter
        if prev is not None:
            dt = (r["ts"] - prev["ts"]).total_seconds()
            d["throughput_per_s"] = round(max(0, r["completed_total"] - prev["completed_total"]) / dt, 3) if dt > 0 else 0
        else:
            d["throughput_per_s"] = None
        out.append(d)
        prev = r
    return out
