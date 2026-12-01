# Independent audit report

Reviewer role: a senior engineer reviewing the finished system before hand-over. The method combined reading
code, running the complete test suite, a clean from-scratch start-up, static analysis (pyflakes, `tsc --strict`),
and checking every design document against the implementation.

## 1. Verdict

**Ready for submission and demonstration.** Every critical and high-severity finding was fixed and re-verified.
The remaining items are documented limitations of scope, not defects.

| Area | Result |
|---|---|
| Proposal compliance | all MVS items (slide 15) and all extensions except broker failover (optional) are implemented; see `TRACEABILITY_MATRIX.md` |
| Distributed-systems correctness | atomic claims, fenced commits, lifecycle trigger, leases on DB time, bounded retries — each with tests |
| Concurrency safety | dispatch locks rows in a fixed order (no deadlock) and uses `SKIP LOCKED`; 20-dispatcher race test passes |
| Failure recovery | crash, pause, partition, timeout, drain, broker and API restart all tested with real processes |
| Security | token auth on every internal route, admin + demo gating, parameterised SQL, no client-controlled code, Docker socket isolated to the agent |
| Deployment | clean `--no-cache` build + empty volume → healthy with 3 workers in 22 s |
| Tests | 150/150 pass (`FINAL_DELIVERY.md` §3) |
| Experiments | A–D2 executed and reproducible from CSVs; no fabricated values |
| Documentation | corrected to match the code (finding A-10) |

## 2. Findings and resolutions

| ID | Severity | Finding | Resolution | Verified by |
|---|---|---|---|---|
| A-01 | High | Autoscaler crash-looped: PostgreSQL ≥ 14 `EXTRACT` returns `numeric` → `Decimal` → `float − Decimal` `TypeError` on every cycle, so scaling never happened | Cast every `EXTRACT(EPOCH …)` to `float8`; the policy coerces timestamps to float defensively | smoke run 3→7→3; `system/test_autoscaling.py` |
| A-02 | High | Stale-message rejection events were written inside the transaction that the 409 rolls back, so they silently vanished | Write the event through an autocommit pool connection before raising | `test_broker.py::test_stale_attempt_cannot_overwrite_committed_result` asserts 2 stale events |
| A-03 | High | Dashboard Demo panel crashed in Chromium: an expression-bodied `useEffect` returned `scrollIntoView()`'s Promise, which React then called as a cleanup | Block-bodied effects; audited all effects | Playwright `admin can run demo scenario C` |
| A-04 | Medium | Scenario E SQL `$1 - interval` was inferred as interval arithmetic → `UndefinedFunctionError` | Explicit `$1::timestamptz` cast | scenario E passes (process and Docker stacks) |
| A-05 | Medium | Batch `vary_seed` started from seed 0, not the type's default, and would add `seed` to types without one | Use the spec's default; only for types with a `seed` field | `test_api.py::test_batch_submission_and_summary` |
| A-06 | Medium | A late RENEW after recovery returned `invalid_state` instead of the real cause | `_diagnose` reports `deadline_exceeded` / `lease_expired` from the attempt status | `test_recovery.py::test_execution_deadline_is_enforced_by_the_broker` |
| A-07 | Medium | Compose built the same backend image 5× in parallel (one `build:` per service); wasteful and fragile on constrained networks | Single build in `migrate`; other services use the image with `pull_policy: never` | `docker compose build --no-cache` + fresh `up` |
| A-08 | Medium | Test files mixed several owners' components; the DB tests imported the broker scheduler | Split by component (scheduler, retry, autoscaler, config, system tests) | 130 tests collected; full suite passes |
| A-09 | Low | Dashboard charts used two y-axes and an unvalidated palette | Small multiples; categorical palette validated (lightness, chroma, CVD, contrast) on the chart surface | screenshots |
| A-10 | Low | Docs drifted: START precondition, test names, module name, two routes missing | Updated `TECHNICAL_DESIGN.md`, `TESTING_STRATEGY.md`, `ARCHITECTURE.md`, `API_CONTRACTS.md` | this review |
| A-11 | Low | Unused imports after the test split | Removed | `pyflakes`: clean |
| A-12 | Low | Bench runner bugs (`KeyError: worker_name`, `mode` sent in a config PUT) | Fixed in `run_experiments.py`; experiment D re-run | `experiment_d*_runs.csv` |

## 3. Residual risks and limitations (accepted, documented)

| ID | Item | Rationale / mitigation |
|---|---|---|
| L-1 | PostgreSQL is a single point of failure | out of scope (S15 lists failover as an extension); committed data is durable on a volume |
| L-2 | With the process backend, a crashed agent leaves orphaned workers that it cannot re-adopt | the Docker backend (default) re-adopts by label; orphans keep working correctly but are unmanaged |
| L-3 | No TLS between components; shared-secret tokens | intended for a trusted network; `docs/MULTI_MACHINE.md` restricts exposed ports |
| L-4 | The agent runs as root with the Docker socket | socket isolated to the agent; token-protected; unpublished port; acts only on labelled containers |
| L-5 | Default tokens are development values | start-up warning; `.env.example` uses `change-me-*` placeholders |
| L-6 | CORS defaults to `*` | local demo convenience; `DTQ_CORS_ORIGINS` restricts it |
| L-7 | Windows Docker Desktop not tested | LF enforcement, PowerShell scripts, configurable ports, standard socket path |
| L-8 | Evaluation on one 4-vCPU VM | documented as local process scaling; multi-machine supported but not measured |

## 4. Security review notes

- **SQL injection:** all values are bound parameters. The only dynamic SQL fragments are whitelisted column
  names (`store.update_config`), constant clauses (analytics) and `int()`-cast numbers (`list_workers`).
- **Code execution:** only registered handler names run. Payloads are Pydantic models with `extra="forbid"` and
  bounds. Image operations come from a whitelist. Results are capped at 64 KiB; request bodies at 8 MiB.
- **Authentication:** constant-time token comparison (`hmac.compare_digest`). Destructive routes need demo mode
  *and* the admin token.
- **Isolation:** workers get no DB credentials (the agent strips them from the environment). CPU tasks run in
  memory-limited child processes.

## 5. Concurrency review notes

- Dispatch locks claimant worker rows `ORDER BY id`, then tasks with `SKIP LOCKED`, inside one transaction; futures
  resolve only after commit.
- Recovery and COMPLETE race on the same row: whichever commits first wins; the loser's guarded UPDATE re-checks
  after the lock and matches nothing.
- Singleton loops (recovery, autoscaler) are leader-elected. Even if leadership overlapped, every action is a
  guarded update.
- Worker-side: one registration lock; deduplication of redelivered assignments; cancellation only on explicit
  revocation or lease loss.
