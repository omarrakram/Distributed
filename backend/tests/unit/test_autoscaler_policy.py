"""Autoscaling decision policy (pure function): sustain windows, cooldown, bounds, hysteresis."""

from dtq.autoscaler.policy import Metrics, PolicyState, ScalingConfig, decide


# ------------------------------------------------------------------ autoscaler
CFG = ScalingConfig(min_workers=3, max_workers=8, scale_up_sustain_seconds=6, scale_down_sustain_seconds=20,
                    cooldown_seconds=15, scale_up_backlog_per_worker=2.0, scale_up_utilization=0.75,
                    scale_down_utilization=0.25)
BUSY = Metrics(queue_depth=20, live_workers=3, busy_workers=3, total_slots=6, busy_slots=6, managed=3)
IDLE = Metrics(queue_depth=0, live_workers=5, idle_workers=5, total_slots=10, busy_slots=0, managed=5)


def test_scale_up_only_after_sustained_pressure():
    d = decide(CFG, PolicyState(desired=3), BUSY, now=100)
    assert d.action == "hold" and d.pressure_since == 100
    d = decide(CFG, PolicyState(desired=3, pressure_since=100), BUSY, now=105)
    assert d.action == "hold"
    d = decide(CFG, PolicyState(desired=3, pressure_since=100), BUSY, now=106.5)
    assert d.action == "scale_up" and d.desired == 4 and d.scaled


def test_cooldown_and_max_bound():
    d = decide(CFG, PolicyState(desired=4, pressure_since=0, last_scale_at=95), BUSY, now=100)
    assert d.action == "hold" and "cooldown" in d.reason
    d = decide(CFG, PolicyState(desired=8, pressure_since=0), BUSY, now=100)
    assert d.action == "hold" and d.desired == 8 and "max" in d.reason


def test_scale_down_requires_idle_workers_sustained_and_respects_min():
    d = decide(CFG, PolicyState(desired=5, idle_since=0), IDLE, now=25)
    assert d.action == "scale_down" and d.desired == 4
    d = decide(CFG, PolicyState(desired=3, idle_since=0), IDLE, now=25)
    assert d.action == "hold" and d.desired == 3
    no_idle = Metrics(queue_depth=0, live_workers=5, idle_workers=0, total_slots=10, busy_slots=1, managed=5)
    assert decide(CFG, PolicyState(desired=5, idle_since=0), no_idle, now=25).action == "hold"


def test_manual_mode_follows_target():
    cfg = ScalingConfig(mode="manual", manual_target=5)
    d = decide(cfg, PolicyState(desired=3), BUSY, now=0)
    assert (d.action, d.desired) == ("manual_target", 5)


def test_hysteresis_prevents_oscillation_under_noisy_load():
    """A load that flickers around the thresholds every few seconds must not cause flapping."""
    state = PolicyState(desired=3)
    actions = []
    for t in range(0, 120):
        m = BUSY if (t // 3) % 2 == 0 else Metrics(queue_depth=1, live_workers=3, busy_workers=2,
                                                    total_slots=6, busy_slots=3, managed=3)
        d = decide(CFG, state, m, now=float(t))
        state = PolicyState(d.desired, d.pressure_since, d.idle_since, t if d.scaled else state.last_scale_at)
        if d.scaled:
            actions.append(d.action)
    assert actions == []  # pressure never sustained for 6 s -> no scaling at all
