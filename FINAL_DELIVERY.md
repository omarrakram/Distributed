# Final delivery

**Project:** Distributed Task Queue with Fault Tolerance and Dynamic Worker Scaling
**Team:** Omar Akram (2023/01749) · Reem Abobakr (2023/01478) · Malak Mohamed (2023/02654) · Lama Hassan Ataturk (2023/00580) · Habiba Ahmed Mahmoud (2023/06098)
**Status:** ready for submission and live demonstration. **All 19 *Must* acceptance criteria are met.** The one
*Should* criterion (AC-19, workers on a second machine) is documented and was simulated on one host (see §5).
Windows Docker Desktop is supported but was not available for testing.

## 1. Completed features

- **Custom broker** (no RabbitMQ or Celery):
  - FIFO + least-utilised round-robin dispatch;
  - capacity-aware long-poll claims;
  - atomic `SKIP LOCKED` dispatch transaction;
  - leases on database time and fencing tokens;
  - idempotent acknowledgements and stale-message rejection;
  - leader-elected recovery.
- **Workers:** independent processes or containers. CPU tasks run in killable, memory-limited child processes.
  Workers send heartbeats, renew leases, report progress, re-register after being declared dead, and drain
  gracefully. There are 7 task types.
- **Fault tolerance:** SUSPECT → DEAD detection, lease and deadline recovery, exponential backoff with jitter,
  bounded attempts → `FAILED`, restart grace after a broker restart.
- **Persistence:** PostgreSQL schema, checksummed migrations, a trigger-enforced state machine, a complete
  attempt and transition history, idempotency keys.
- **Dynamic scaling:** an autoscaler (measure → decide → act → wait, hysteresis, cooldown, min/max, manual and
  auto modes, decisions log) driving a worker agent that starts, stops, kills and pauses real Docker containers
  (or OS processes).
- **Dashboard:** 8 live pages (Overview, Architecture, Tasks, Workers, Autoscaling, Analytics, Logs, Demo) over
  REST + WebSocket, with admin unlock and a validated accessible chart palette.
- **Demo mode:** self-verifying scenarios A–G, scoped reset, terminal runner (`scripts/run_scenarios.py`).
- **Evaluation:** experiments A, B, C, D, D2 measured, with CSVs, figures and `RESULTS.md`.
- **Documentation:**
  - planning: requirements, architecture, technical design, database design, API contracts, implementation plan,
    testing strategy, risk register, acceptance criteria;
  - report, demo script, presentation outline, multi-machine guide, recovery and evaluation docs;
  - traceability matrix, audit report;
  - study guides for all 5 members plus a shared guide; viva Q&A.

## 2. Exact start-up commands

```bash
cp .env.example .env
```

```bash
docker compose up --build
```

Dashboard: http://localhost:8080 · API and OpenAPI docs: http://localhost:8000/docs · admin token: the value of
`DTQ_ADMIN_TOKEN` in `.env`.

To stop (add `--volumes` to also delete the database):

```bash
scripts/stop.sh
```

On Windows use `scripts\start.ps1` and `scripts\stop.ps1`.

To show measured benchmark results on a fresh dashboard:

```bash
python benchmarks/publish_results.py
```

## 3. Test results (executed 2026-11-26 on a freshly built stack)

The run was `scripts/run_tests.sh --e2e`, which writes full logs to `docs/test-results/` (generated files, not
version-controlled).

| Suite | Result |
|---|---|
| Backend unit | 48 passed |
| Backend integration (DB 31, broker 12, recovery 7, concurrency 1, API + WebSocket 14) | 65 passed |
| Backend system — real OS processes: SIGKILL, SIGSTOP, TCP-proxy partitions, timeouts, SIGTERM drain, broker crash + restart, API restart, autoscaling | 9 passed |
| End-to-end on the Docker stack (health + scenarios A–G) | 8 passed |
| Frontend unit (Vitest) | 13 passed |
| Frontend end-to-end (Playwright, Chromium) | 7 passed |
| **Total** | **150 passed, 0 failed** |

Static analysis: `pyflakes` clean; `tsc --strict` clean.

**Clean start-up test:** all containers and the database volume were removed, every image was rebuilt with
`--no-cache`, and `docker compose up -d` brought the stack to healthy, with 3 worker containers, in **22 s**.

## 4. Benchmark results (measured; `benchmarks/results/RESULTS.md`)

| Experiment | Key result |
|---|---|
| A — scalability, 24 tasks per run, 3 trials | Waiting-bound speedup 2.00 / 3.00 / **4.76×** at 2 / 3 / 5 workers. CPU-bound 1.93 / 2.95 / **3.54×**, limited by 4 shared vCPUs (per-task time 0.85 → 1.15 s). |
| B — SIGKILL a busy worker, 3 trials | 3/3 affected tasks recovered; 0 failures; detection 9.28–9.92 s (timeout 10 s); restart on another worker after 13.9–14.6 s. |
| C — workload growth, 10 → 200 tasks on 3 workers | Throughput saturates at ≈ 11 tasks/s; mean queue wait rises from 0.46 s to 8.87 s; max queue depth 164. |
| D — short bursts, fixed vs auto | Completion −5 %, p95 −14 %, +14 % worker-seconds (peak 4 workers). |
| D2 — sustained burst, fixed vs auto | Completion **−40 %**, p95 −40 %, +2 % worker-seconds (peak 7 workers). |

Environment: 1 VM, Intel Xeon 2.1 GHz, 4 vCPUs, 15.7 GiB RAM, Docker 29.9.3, all on one host. These are
**local process scaling** results, not multi-machine.

## 5. Acceptance criteria (`docs/ACCEPTANCE_CRITERIA.md`)

| Criterion | Status |
|---|---|
| AC-01 | ✅ |
| AC-02 | ✅ |
| AC-03 | ✅ |
| AC-04 | ✅ |
| AC-05 | ✅ |
| AC-06 | ✅ |
| AC-07 | ✅ |
| AC-08 | ✅ |
| AC-09 | ✅ |
| AC-10 | ✅ |
| AC-11 | ✅ (Scenario D: 3→7 containers) |
| AC-12 | ✅ (Scenario E: back to 3, 0 interrupted) |
| AC-13 | ✅ |
| AC-14 | ✅ |
| AC-15 | ✅ |
| AC-16 | ✅ |
| AC-17 | ✅ |
| AC-18 | ✅ |
| AC-19 | ◐ — documented and simulated with host processes; no second machine was available |
| AC-20 | ✅ — see `TEAM_HANDOVER/00_MASTER_HANDOVER/FINAL_VERIFICATION.md` |

## 6. Remaining limitations (see `docs/AUDIT_REPORT.md` §3)

- PostgreSQL is a single point of failure, and the default deployment runs one broker; failover is future work.
- At-least-once execution: duplicate executions are possible, duplicate results are not.
- Evaluated on one 4-vCPU host; real multi-machine scaling was not measured.
- No TLS between components (shared-secret tokens on a trusted network); the agent holds the Docker socket.
- Windows Docker Desktop was not tested (portability measures are in place).
- The process-backend agent cannot re-adopt workers after its own crash (the Docker backend can).

## 7. Git and hand-over

All seven stages are on `main`. Each stage was committed from its owner's GitHub account and merged in dependency
order: stage 1 on 2026-11-26, stages 2–6 through pull requests #1–#5, stage 7 on 2026-12-01. `TEAM_HANDOVER/`
(outside the source tree) contains the five contribution packages, personalised Git instructions, the integration
order and a reconstruction test. The report's Appendix C lists each member's responsibilities.
