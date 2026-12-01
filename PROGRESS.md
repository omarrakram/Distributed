# Progress Tracker

Persistent roadmap so work can resume after interruption. Update after every milestone.

**Git policy:** each member commits and pushes their own stage, in dependency order. All seven stages are on `main` (2026-12-01).

## Environment (verified 2026-11-25)
* Ubuntu 24.04 VM, 4 vCPU (Intel Xeon 2.1 GHz), 15 GiB RAM
* Docker 29.9.3 + Compose v5.7.1 (daemon started manually with `dockerd`)
* PostgreSQL 16 (local service, used for tests), Python 3.12 venv, Node 22.23

## Milestones

| # | Milestone | Status | Notes |
|---|---|---|---|
| P1 | Planning docs (10 files) | done | docs/*.md |
| M0 | Foundations (config, logging, shared models) | done | dtq/common |
| M1 | Database (migrations, triggers, repositories) | done | migrations verified idempotent; trigger rejects illegal transitions |
| M2 | Prototype (API + broker + worker roundtrip) | done | all 7 task types executed by 3 worker processes |
| M3 | Parallel workers / fair dispatch | done | scenario A: 3 workers, concurrency 6 |
| M4 | Task tracking | done | detail = attempts + transitions + events |
| M5 | Retry + recovery + fencing | done | scenarios B, C, G pass (SIGKILL, retries, SIGSTOP stale result) |
| M6 | Persistence / restart | done | scenario F with real broker container restart; system tests for broker & API restart |
| M7 | Monitoring (WS + dashboard) | done | 8 pages; Vitest 13 + Playwright 7 passing |
| M8 | Agent + autoscaler | done | scenarios D, E: 3→7 workers and back to 3, 0 interrupted tasks |
| M9 | Demo scenarios A–G | done | all PASS on docker stack (tests/e2e) and process stack |
| M10 | Experiments A–D | done | A, B, C, D, D2 measured; CSVs, figures, `benchmarks/results/RESULTS.md` |
| M11 | Documentation set | done | report, demo script, presentation, study guides, viva Q&A, traceability, audit |
| M12 | Team handover + reconstruction | done | `TEAM_HANDOVER/` (outside the repository); reconstruction test results in `TEAM_HANDOVER/00_MASTER_HANDOVER/FINAL_VERIFICATION.md` |

## Test runs log
* 2026-11-25 smoke: broker + 3 worker processes, 8 tasks of all types → all correct (π(3e6)=216816).
* 2026-11-25 smoke: autoscaler with process agent scaled 3→7→3; fixed Decimal/float bug (EXTRACT returns numeric on PG≥14 → cast ::float8).
* 2026-11-25 smoke: full HTTP stack; scenarios A–G all PASSED (E needed a $1::timestamptz cast fix).
* 2026-11-26 unplanned environment restart killed dockerd/PostgreSQL: on restart the compose stack self-healed (old workers declared DEAD, autoscaler started 3 replacements).
* 2026-11-26 Playwright E2E found a real bug (useEffect returned scrollIntoView's Promise) → fixed.
* 2026-11-26 scripts/run_tests.sh --e2e: backend 122 passed, frontend unit 13 passed, compose e2e 8 passed, Playwright 7 passed (logs written locally to docs/test-results/, not version-controlled).
* 2026-11-26 clean start-up test: containers and database volume removed, images rebuilt with `--no-cache`; `docker compose up -d` healthy with 3 worker containers in 22 s.
* 2026-11-26 experiments A, B, C, D, D2 executed on the compose stack (an unplanned restart interrupted the first run of C; C and D were re-run from scratch).

## Open issues / blockers
* Behind a TLS-inspecting proxy, Docker builds need the proxy CA as an optional BuildKit secret (see the comments in `backend/Dockerfile` and `frontend/Dockerfile`); not needed on normal networks.
* Windows Docker Desktop not available here: compatibility measures in place but untested on Windows.
