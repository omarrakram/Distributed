"""Autoscaling decision policy — a pure function (no I/O), so it is fully unit-testable.

MEASURE → DECIDE → ACT → WAIT (proposal slide 14):

* scale up by ``scale_step`` when the backlog per worker ≥ ``scale_up_backlog_per_worker``
  AND utilization ≥ ``scale_up_utilization``, sustained for ``scale_up_sustain_seconds``;
* scale down by 1 when backlog ≤ ``scale_down_backlog`` AND utilization ≤
  ``scale_down_utilization`` AND at least one worker is idle, sustained for
  ``scale_down_sustain_seconds``;
* never more often than once per ``cooldown_seconds``; always within [min, max].

Different up/down thresholds and sustain windows give hysteresis, preventing oscillation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

HARD_MAX_WORKERS = 16


@dataclass
class ScalingConfig:
    mode: str = "auto"
    min_workers: int = 3
    max_workers: int = 8
    manual_target: int = 3
    worker_capacity: int = 2
    scale_up_backlog_per_worker: float = 2.0
    scale_up_utilization: float = 0.75
    scale_down_utilization: float = 0.25
    scale_down_backlog: int = 0
    scale_up_sustain_seconds: float = 6
    scale_down_sustain_seconds: float = 20
    cooldown_seconds: float = 15
    interval_seconds: float = 2.0
    scale_step: int = 1
    graceful_timeout_seconds: float = 30

    @classmethod
    def from_row(cls, row: Any) -> "ScalingConfig":
        fields = cls.__dataclass_fields__
        return cls(**{k: row[k] for k in fields if k in row})


@dataclass
class Metrics:
    queue_depth: int = 0          # eligible backlog: PENDING + RETRY_WAIT whose backoff elapsed
    retry_wait: int = 0           # RETRY_WAIT still backing off
    assigned: int = 0
    running: int = 0
    live_workers: int = 0         # registered ACTIVE/SUSPECT (not draining)
    busy_workers: int = 0
    idle_workers: int = 0
    total_slots: int = 0
    busy_slots: int = 0
    managed: int = 0              # agent processes counted toward capacity (starting/running/paused)

    @property
    def utilization(self) -> float:
        return self.busy_slots / self.total_slots if self.total_slots else 0.0

    def as_dict(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        d["utilization"] = round(self.utilization, 3)
        return d


@dataclass
class PolicyState:
    desired: int
    pressure_since: float | None = None
    idle_since: float | None = None
    last_scale_at: float | None = None


@dataclass
class Decision:
    desired: int
    action: str                   # scale_up | scale_down | manual_target | hold
    reason: str
    pressure_since: float | None = None
    idle_since: float | None = None
    scaled: bool = False
    detail: dict[str, Any] = field(default_factory=dict)


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def decide(cfg: ScalingConfig, st: PolicyState, m: Metrics, now: float) -> Decision:
    if cfg.mode == "manual":
        target = clamp(cfg.manual_target, 0, HARD_MAX_WORKERS)
        return Decision(target, "manual_target" if target != st.desired else "hold",
                        f"manual mode: target {target} worker(s)")

    # Timestamps may come from the database as Decimal/str-like numbers: normalise to float.
    st = PolicyState(
        desired=int(st.desired),
        pressure_since=None if st.pressure_since is None else float(st.pressure_since),
        idle_since=None if st.idle_since is None else float(st.idle_since),
        last_scale_at=None if st.last_scale_at is None else float(st.last_scale_at),
    )
    desired = clamp(st.desired, cfg.min_workers, cfg.max_workers)
    workers = max(1, m.managed)
    backlog_per_worker = m.queue_depth / workers
    util = m.utilization
    pressure = (m.queue_depth > 0 and backlog_per_worker >= cfg.scale_up_backlog_per_worker
                and util >= cfg.scale_up_utilization)
    low = (m.queue_depth <= cfg.scale_down_backlog and util <= cfg.scale_down_utilization
           and m.idle_workers >= 1)
    pressure_since = (st.pressure_since if st.pressure_since is not None else now) if pressure else None
    idle_since = (st.idle_since if st.idle_since is not None else now) if low else None
    cooldown_left = 0.0 if st.last_scale_at is None else max(0.0, cfg.cooldown_seconds - (now - st.last_scale_at))
    detail = {"backlog_per_worker": round(backlog_per_worker, 2), "utilization": round(util, 3),
              "cooldown_left_s": round(cooldown_left, 1)}

    if pressure and now - pressure_since >= cfg.scale_up_sustain_seconds:
        sustained = now - pressure_since
        if desired >= cfg.max_workers:
            return Decision(desired, "hold", f"backlog high but already at max_workers={cfg.max_workers}",
                            pressure_since, idle_since, detail=detail)
        if cooldown_left > 0:
            return Decision(desired, "hold", f"backlog high but in cooldown ({cooldown_left:.0f}s left)",
                            pressure_since, idle_since, detail=detail)
        new = min(cfg.max_workers, desired + cfg.scale_step)
        return Decision(
            new, "scale_up",
            f"queue depth {m.queue_depth} ({backlog_per_worker:.1f}/worker ≥ {cfg.scale_up_backlog_per_worker}) "
            f"and utilization {util:.0%} ≥ {cfg.scale_up_utilization:.0%} sustained {sustained:.0f}s "
            f"→ {desired}→{new} workers",
            None, None, scaled=True, detail=detail,
        )
    if low and now - idle_since >= cfg.scale_down_sustain_seconds:
        sustained = now - idle_since
        if desired <= cfg.min_workers:
            return Decision(desired, "hold", f"idle capacity but already at min_workers={cfg.min_workers}",
                            pressure_since, idle_since, detail=detail)
        if cooldown_left > 0:
            return Decision(desired, "hold", f"idle capacity but in cooldown ({cooldown_left:.0f}s left)",
                            pressure_since, idle_since, detail=detail)
        new = max(cfg.min_workers, desired - 1)
        return Decision(
            new, "scale_down",
            f"backlog {m.queue_depth} ≤ {cfg.scale_down_backlog}, utilization {util:.0%} ≤ "
            f"{cfg.scale_down_utilization:.0%}, {m.idle_workers} idle worker(s) sustained {sustained:.0f}s "
            f"→ {desired}→{new} workers",
            None, None, scaled=True, detail=detail,
        )
    reason = "pressure building" if pressure else "low load building" if low else "load within thresholds"
    return Decision(desired, "hold", reason, pressure_since, idle_since, detail=detail)
