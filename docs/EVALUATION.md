# Experimental evaluation

Owner: Habiba Ahmed Mahmoud. The measured numbers, tables and figures are in `benchmarks/results/RESULTS.md`
(generated from the CSVs by `benchmarks/analyze.py`). This document describes the method and summarises the
findings. **No figure was estimated or invented.**

## Method (proposal slide 17 + brief §15)

| | |
|---|---|
| System under test | the Docker Compose deployment (broker, API, autoscaler, agent, PostgreSQL 16, worker containers) |
| Host | 1 VM, Intel Xeon 2.1 GHz, **4 vCPUs**, 15.7 GiB RAM, Docker 29.9.3 (recorded in `results/environment.json`) |
| Driver | `benchmarks/run_experiments.py` uses only the public API (batch submission, manual capacity, kill) |
| Measurements | per-task timestamps written by the system: `created_at`, `first_assigned_at`, `started_at`, `completed_at`; attempt records; `docker stats` CPU |
| Isolation | each run waits for an empty queue; benchmark tasks use the `bench` namespace; autoscaling disabled for fixed-capacity runs |
| Repetition | A and B: 3 trials per configuration; C, D, D2: 2 trials (mean ± sd reported) |
| Workloads | CPU-bound: `matrix_multiply` 230×230 (≈ 0.85 s); waiting-bound: `delay` 1 s; growth: `matrix_multiply` 120×120 (≈ 0.2 s); scaling: `delay` 2 s |

Definitions: throughput = completed / (last completion − first submission); speedup(N) = T1/TN;
efficiency = speedup/N; latency = completion − creation; queue wait = first assignment − creation.

## Findings

| Experiment | Question | Result (measured) |
|---|---|---|
| A — Scalability | How does throughput grow with 1/2/3/5 workers? | Waiting-bound: 2.00× / 3.00× / 4.76× (efficiency 1.00 / 1.00 / 0.95). CPU-bound: 1.93× / 2.95× / **3.54×** (efficiency 0.71 at 5) — limited by 4 shared vCPUs (per-task time 0.85 → 1.15 s). |
| B — Fault injection | What happens when a busy worker is SIGKILLed? | 3/3 trials: the affected task recovered and all 9 tasks completed; detection 9.28–9.92 s (dead timeout 10 s); restart on another worker 13.9–14.6 s after the kill (waits for a free slot); 0 failures. |
| C — Workload growth | What happens as the submitted volume grows (10 → 200 tasks)? | Throughput saturates at ≈ 11 tasks/s; mean queue wait grows from 0.46 s to 8.87 s (p95 16.9 s); max queue depth 164; PostgreSQL CPU stays below 10 %. |
| D — Bursts | Fixed 3 workers vs autoscaling under short bursts? | Completion −5 %, p95 latency −14 %, +14 % worker-seconds; peak 4 workers — the bursts are shorter than the controller's reaction time. |
| D2 — Sustained load | The same comparison for one 160-task burst? | Completion **−40 %** (55.0 s → 33.1 s), p95 latency −40 %, **+2 % worker-seconds**; peak 7 workers. |

## Interpretation

1. **Distribution works and is efficient** for waiting-bound work (near-linear speedup), which is what a task
   queue mostly carries (I/O, external calls).
2. **CPU-bound scaling on one machine is bounded by cores** (slide 14). Real horizontal scaling needs more
   machines — supported by the design (`docs/MULTI_MACHINE.md`) but not measured here.
3. **Recovery time is governed by configuration**, not luck: detection ≈ the dead timeout; total recovery adds the
   backoff plus waiting for capacity. Shorter timeouts mean faster recovery but more false suspicions.
4. **Autoscaling pays off for sustained demand**; for very short bursts it costs extra capacity for little gain.
   Tuning the sustain and cooldown windows is a trade-off between responsiveness and stability.

## Threats to validity

Shared VM noise (mitigated with repeated trials and sd); all components on one host (CPU contention); short runs;
`docker stats` sampling every ~2 s is coarse; the bench namespace shares the database with other data (queries
are indexed, PostgreSQL CPU < 10 %). Multi-machine behaviour was not measured.

## Reproduce

```bash
docker compose up -d --build
```

```bash
pip install -r benchmarks/requirements.txt
```

```bash
python benchmarks/run_experiments.py --experiments A,B,C,D,D2 --trials 3
```

```bash
python benchmarks/analyze.py
```

Figures: `benchmarks/results/figures/*.png`. Tables: `benchmarks/results/RESULTS.md`.
