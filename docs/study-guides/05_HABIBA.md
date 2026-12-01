# Study guide — Habiba Ahmed Mahmoud (2023/06098): Dashboard, scaling and evaluation

## 1. Relevant source files

| File | What it is |
|---|---|
| `backend/dtq/autoscaler/policy.py` | **pure** decision function `decide()` (thresholds, sustain windows, cooldown, min/max) |
| `backend/dtq/autoscaler/controller.py` | control loop: measure → decide → reconcile through agents; commands; decisions; samples; leader election |
| `backend/dtq/autoscaler/store.py` | config, state, decisions, metrics samples, command queue (SQL) |
| `backend/dtq/agent/app.py`, `backends.py`, `client.py` | worker-management agent: real Docker containers or OS processes; start/stop/kill/pause; hard cap |
| `backend/dtq/api/analytics.py` | analytics queries (per-minute series, per-type stats, recovery delays, utilisation) |
| `frontend/**` | React + TypeScript + Tailwind dashboard (8 pages), Vitest and Playwright tests |
| `benchmarks/run_experiments.py`, `analyze.py`, `results/**` | experiments A–D2, measured CSVs, figures, `RESULTS.md` |
| `backend/tests/unit/test_autoscaler_policy.py`, `tests/system/test_autoscaling.py` | policy tests; real processes scaled up and down |
| `docs/EVALUATION.md` | evaluation methodology and results |

## 2. Responsibilities

The extensions from slide 6 (*monitoring dashboard*, *scaling controller*) and the whole evaluation (slide 17):
make the system observable, make capacity follow demand **with real workers**, and measure performance objectively.

## 3. Key implementation decisions

1. **The autoscaler is the single owner of worker count.** Manual mode is just a fixed target; UI capacity
   buttons change that target; graceful stops go through a command queue. Two components can never fight over capacity.
2. **A separate actuator (the agent)** holds the Docker socket. The public API cannot start containers itself.
   The agent only touches containers carrying its own labels and enforces a hard cap (`DTQ_AGENT_MAX_WORKERS`).
3. **Hysteresis against oscillation:** different up/down thresholds, separate sustain windows (6 s up,
   20 s down), a shared cooldown (15 s), and at most 2 starts per cycle.
4. **Count processes, not registrations:** `actual` counts agent processes that are starting or running, so a
   worker that is still booting is not started twice.
5. **Only idle workers are removed** in auto mode, least recently used first, drained gracefully.
6. **Leader election** (advisory lock) so two autoscaler replicas never act together.
7. **Dashboard data is never synthesised:** REST for state, WebSocket for live events and snapshots, and
   analytics computed from task timestamps and samples.
8. **Charts follow a validated palette** (CVD-safe categorical slots on the dark surface), use one y-axis per
   chart (small multiples instead of dual axes), and reserve status colours for states.

## 4. Important algorithms

**Policy (`decide`):**
```
manual:  desired = manual_target
auto:    pressure = queue>0 ∧ queue/workers ≥ 2.0 ∧ utilization ≥ 0.75
         low      = queue ≤ 0 ∧ utilization ≤ 0.25 ∧ idle workers ≥ 1
         if pressure sustained ≥ 6 s ∧ cooldown elapsed ∧ desired < max: desired += step  (reset timer)
         elif low sustained ≥ 20 s ∧ cooldown elapsed ∧ desired > min: desired −= 1
         else hold (reason recorded: "pressure building", "in cooldown", "at max", …)
```
**Reconcile:** `actual < desired` → start ≤ 2 workers on the agent with the most free capacity (`replace` if a
worker died); `actual > desired` → drain the least-recently-used idle worker via the broker, then a graceful
`stop` via the agent.

**Evaluation metrics:** throughput = completed / (last completion − first submission); speedup = T1/TN;
efficiency = speedup/N; latency = completion − creation; queue wait = first assignment − creation; recovery delay
= next attempt start − kill time; worker-seconds = Σ live workers sampled each second.

## 5. Communication with other components

| Peer | Interface |
|---|---|
| PostgreSQL | metrics queries, `autoscaler_config/state`, `scaling_decisions`, `metrics_samples`, `control_commands` |
| Agent(s) | `GET/POST /v1/workers`, `/stop`, `/kill`, `/pause` with `X-Agent-Token` |
| Broker | `POST /v1/workers/{id}/drain` before stopping a worker |
| Docker Engine | the agent's backend creates `dtq-worker-*` containers on `dtq-net` |
| API → dashboard | `/api/v1/*` + `/ws`; the dashboard never talks to the broker or agent directly |

## 6. Theory

- **Feedback control loops** (MAPE-K: monitor, analyse, plan, execute); hysteresis and cooldown versus oscillation.
- **Kubernetes HPA analogy:** `desired = ceil(current × metric / target)`, with a scale-down stabilisation window
  (default 300 s). We use step changes with sustain windows instead.
- **Little's law** L = λW: with fixed capacity, more load means a longer wait (Experiment C).
- **Amdahl's law and shared resources:** CPU speedup stops at the physical cores (Experiment A, slide 14).
- **Observability:** metrics, logs and events; dashboards derived from the system of record.

## 7. Failure scenarios

| Scenario | Behaviour |
|---|---|
| Worker crashes | `replace` decision restores capacity (Scenario B shows the replacement container) |
| Agent unreachable | autoscaler holds (`hold`, outcome `suppressed`) instead of guessing |
| Autoscaler crashes | workers keep running; the restarted leader continues from the persisted state |
| Flapping load | sustain windows + cooldown → no actions (unit test with an oscillating load) |
| Scale-down during work | only idle workers; graceful drain; Experiment E: 0 interrupted tasks |
| WebSocket drop | dashboard reconnects with backoff and back-fills events |

## 8. Demonstration responsibilities

Scenarios D and E (scale up and down with real containers, decisions with reasons), the Analytics page, and the
results slides (Experiments A–D2).

## 9. Code walkthrough

### 9.1 `autoscaler/policy.py`
`ScalingConfig`, `Metrics` (with `utilization` as a property), `PolicyState`, `Decision`. `decide()` is
deterministic for a given `now`, so tests can step through time. Timestamps are normalised to float (PostgreSQL
returns numeric for `EXTRACT` — a real bug we found).

### 9.2 `autoscaler/controller.py`
`run_forever` touches the health file, loads the config each loop, runs `cycle` only as leader, and sleeps
`interval_seconds`. `cycle`: inventories → metrics → (first run: initial desired) → commands → `decide` →
record decision → `_reconcile` → save state → sample. `_pick_victims` ranks: unregistered processes, then idle
(least recently used), then (manual mode only) busy, by load.

### 9.3 `agent/backends.py`
`DockerBackend.start` runs `python -m dtq worker` in a new container (labels `dtq.managed`, `dtq.agent_id`,
`dtq.worker_name`, optional CPU and memory limits, `init`). `stop` = `docker stop -t` (SIGTERM → drain), `kill` =
SIGKILL, `pause` = cgroup freeze. `ProcessBackend` does the same with OS process groups (SIGTERM to the worker
only, so its child processes can finish; SIGKILL/SIGSTOP to the whole group). `adopt()` re-attaches to
containers after an agent restart.

### 9.4 Frontend (`frontend/src`)
`api/live.tsx`: WebSocket provider (exponential reconnect, REST back-fill, bounded event buffer). `lib/admin.tsx`:
admin unlock (token verified by the API, kept in `sessionStorage`). `pages/*`: Overview, Architecture (SVG
topology from `/system/topology`), Tasks (submit, batch, filters, drawer with attempts and transitions),
Workers (drain, kill, freeze), Autoscaling, Analytics, Logs, Demo.

### 9.5 `benchmarks/run_experiments.py`
Uses only the public API: manual mode for fixed worker counts, batch submission, then metrics from task timestamps.
Writes CSVs and records runs via `POST /api/v1/benchmarks`, so the Analytics page shows them.

## 10. Expected questions and answers

**Q: Does the autoscaler really create workers?** Yes. The agent calls the Docker Engine API to create and start
`dtq-worker-*` containers (visible in `docker ps`); the new process registers with the broker. In process mode it
spawns OS processes. `system/test_autoscaling.py` checks the PIDs are alive with `os.kill(pid, 0)`.

**Q: How do you stop it from oscillating?** Hysteresis (scale up at ≥ 75 % utilisation, down at ≤ 25 %),
sustain windows, a cooldown between actions, step size 1, a per-cycle start limit, and hard bounds (DB CHECK
`max ≤ 16`, agent cap). A unit test feeds a load flickering every 3 s and gets zero scaling actions.

**Q: Why did autoscaling help little in Experiment D?** Each burst drained in about 14 s, less than the
controller's reaction time (6 s sustain + cooldown + container start), so it added one worker per burst. With
sustained load (D2) it reached 7 workers and cut completion time by about 40 % for about the same worker-seconds.
This is the classic trade-off between reaction speed and stability.

**Q: Why does CPU speedup flatten?** The host has 4 vCPUs shared with PostgreSQL, the broker and the API. Beyond
about 3–4 CPU-bound workers, per-task execution time rises (0.85 s → 1.15 s at 5 workers). Waiting-bound tasks
keep scaling (4.76× at 5 workers). Proposal slide 14 predicted this.

**Q: Are the dashboard numbers real?** Every figure is computed from database records (task timestamps, attempts,
`metrics_samples`) or measured events. Benchmark numbers come from CSVs produced by actual runs; `analyze.py`
derives every summary value.

**Q: How do you measure recovery delay?** Kill time comes from the database clock in the kill response. Detection
is the lost attempt's `finished_at` minus the kill time. Restart is the next attempt's `started_at` minus the kill
time. Experiment B measured 9.6 s detection on average, matching the 10 s dead timeout.
