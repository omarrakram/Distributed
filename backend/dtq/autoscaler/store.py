"""Database access for the autoscaler: configuration, state, decisions, metrics, commands."""

from __future__ import annotations

from typing import Any

import asyncpg

from dtq.autoscaler.policy import Metrics, ScalingConfig

CONFIG_FIELDS = tuple(ScalingConfig.__dataclass_fields__)


async def load_config(conn: asyncpg.Connection | asyncpg.Pool) -> ScalingConfig:
    row = await conn.fetchrow("SELECT * FROM autoscaler_config WHERE id = 1")
    return ScalingConfig.from_row(row)


async def config_row(conn: asyncpg.Connection | asyncpg.Pool) -> dict[str, Any]:
    return dict(await conn.fetchrow("SELECT * FROM autoscaler_config WHERE id = 1"))


async def update_config(conn: asyncpg.Connection, changes: dict[str, Any], updated_by: str) -> dict[str, Any]:
    """Apply a validated partial update; database CHECK constraints are the final guard."""
    changes = {k: v for k, v in changes.items() if k in CONFIG_FIELDS}
    if not changes:
        return await config_row(conn)
    sets = ", ".join(f"{k} = ${i + 1}" for i, k in enumerate(changes))
    args = list(changes.values()) + [updated_by]
    await conn.execute(
        f"UPDATE autoscaler_config SET {sets}, updated_at = now(), updated_by = ${len(args)} WHERE id = 1", *args
    )
    return await config_row(conn)


async def load_state(conn: asyncpg.Connection | asyncpg.Pool) -> dict[str, Any]:
    return dict(await conn.fetchrow(
        """SELECT *, EXTRACT(EPOCH FROM pressure_since)::float8 AS pressure_ts, EXTRACT(EPOCH FROM idle_since)::float8 AS idle_ts,
                  EXTRACT(EPOCH FROM last_scale_at)::float8 AS last_scale_ts,
                  EXTRACT(EPOCH FROM (now() - heartbeat_at))::float8 AS heartbeat_age_s
             FROM autoscaler_state WHERE id = 1"""
    ))


async def save_state(conn: asyncpg.Connection | asyncpg.Pool, *, desired: int, actual: int, leader_id: str,
                     pressure_since: float | None, idle_since: float | None, last_scale_at: float | None,
                     last_decision: str, last_metrics: dict[str, Any]) -> None:
    await conn.execute(
        """UPDATE autoscaler_state
              SET desired_workers = $1, actual_workers = $2, leader_id = $3, heartbeat_at = now(),
                  pressure_since = to_timestamp($4), idle_since = to_timestamp($5),
                  last_scale_at = to_timestamp($6), last_decision = $7, last_metrics = $8
            WHERE id = 1""",
        desired, actual, leader_id, pressure_since, idle_since, last_scale_at, last_decision, last_metrics,
    )


async def record_decision(conn: asyncpg.Connection | asyncpg.Pool, *, mode: str, action: str, from_workers: int,
                          to_workers: int, reason: str, metrics: dict[str, Any] | None = None,
                          outcome: str = "executed", error: str | None = None) -> None:
    await conn.execute(
        """INSERT INTO scaling_decisions (mode, action, from_workers, to_workers, reason, metrics, outcome, error)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
        mode, action, from_workers, to_workers, reason[:1000], metrics or {}, outcome, error,
    )


async def recent_decisions(conn: asyncpg.Connection | asyncpg.Pool, limit: int = 100) -> list[dict[str, Any]]:
    rows = await conn.fetch("SELECT * FROM scaling_decisions ORDER BY id DESC LIMIT $1", limit)
    return [dict(r) for r in rows]


async def collect_metrics(conn: asyncpg.Connection | asyncpg.Pool) -> tuple[Metrics, dict[str, int]]:
    q = await conn.fetchrow(
        """SELECT
             count(*) FILTER (WHERE status = 'PENDING'
                              OR (status = 'RETRY_WAIT' AND available_at <= now())) AS queue_depth,
             count(*) FILTER (WHERE status = 'RETRY_WAIT' AND available_at > now()) AS retry_wait,
             count(*) FILTER (WHERE status = 'ASSIGNED') AS assigned,
             count(*) FILTER (WHERE status = 'RUNNING') AS running
           FROM tasks WHERE status IN ('PENDING', 'RETRY_WAIT', 'ASSIGNED', 'RUNNING')"""
    )
    w = await conn.fetchrow(
        """SELECT count(*) AS live,
                  coalesce(sum(capacity), 0) AS slots,
                  count(*) FILTER (WHERE active > 0) AS busy,
                  count(*) FILTER (WHERE active = 0) AS idle,
                  coalesce(sum(least(active, capacity)), 0) AS busy_slots
             FROM (SELECT w.capacity,
                          (SELECT count(*) FROM tasks t WHERE t.assigned_worker_id = w.id
                              AND t.status IN ('ASSIGNED', 'RUNNING')) AS active
                     FROM workers w WHERE w.status IN ('ACTIVE', 'SUSPECT')) x"""
    )
    totals = await conn.fetchrow(
        """SELECT count(*) AS submitted,
                  count(*) FILTER (WHERE status = 'COMPLETED') AS completed,
                  count(*) FILTER (WHERE status = 'FAILED') AS failed
             FROM tasks"""
    )
    m = Metrics(queue_depth=q["queue_depth"], retry_wait=q["retry_wait"], assigned=q["assigned"],
                running=q["running"], live_workers=w["live"], busy_workers=w["busy"], idle_workers=w["idle"],
                total_slots=int(w["slots"]), busy_slots=int(w["busy_slots"]))
    return m, {k: int(totals[k]) for k in ("submitted", "completed", "failed")}


async def insert_sample(conn: asyncpg.Connection | asyncpg.Pool, m: Metrics, totals: dict[str, int],
                        desired: int) -> None:
    await conn.execute(
        """INSERT INTO metrics_samples (queue_depth, retry_wait, assigned, running, submitted_total,
                                        completed_total, failed_total, live_workers, busy_workers, idle_workers,
                                        total_slots, busy_slots, utilization, desired_workers, managed_workers)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)""",
        m.queue_depth, m.retry_wait, m.assigned, m.running, totals["submitted"], totals["completed"],
        totals["failed"], m.live_workers, m.busy_workers, m.idle_workers, m.total_slots, m.busy_slots,
        m.utilization, desired, m.managed,
    )


async def live_workers(conn: asyncpg.Connection | asyncpg.Pool) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """SELECT w.id, w.name, w.agent_id, w.status, w.capacity, w.last_assigned_at, w.registered_at,
                  (SELECT count(*) FROM tasks t WHERE t.assigned_worker_id = w.id
                      AND t.status IN ('ASSIGNED', 'RUNNING')) AS active
             FROM workers w WHERE w.status IN ('ACTIVE', 'SUSPECT', 'DRAINING')
            ORDER BY w.registered_at DESC"""
    )
    return [dict(r) for r in rows]


async def claim_commands(conn: asyncpg.Connection, limit: int = 10) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """SELECT id, command, args, requested_by FROM control_commands
            WHERE status = 'pending' ORDER BY id LIMIT $1 FOR UPDATE SKIP LOCKED""",
        limit,
    )
    return [dict(r) for r in rows]


async def finish_command(conn: asyncpg.Connection | asyncpg.Pool, command_id: int, ok: bool,
                         result: dict[str, Any]) -> None:
    await conn.execute(
        "UPDATE control_commands SET status = $2, result = $3, processed_at = now() WHERE id = $1",
        command_id, "done" if ok else "failed", result,
    )
