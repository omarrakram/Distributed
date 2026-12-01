# Requirements traceability matrix

Requirement IDs come from `docs/REQUIREMENTS.md`. Test paths are relative to `backend/tests/` unless they start
with `frontend/`. Scenarios A–G are the demo scenarios (`backend/dtq/api/demo.py`). Experiments refer to
`benchmarks/results/RESULTS.md`.

| ID | Requirement (source) | Implementation | Automated tests | Demo / evidence |
|---|---|---|---|---|
| FR-01 | Submit a task, validate, return a unique id (S5, S13) | `api/routes/tasks.py`, `common/task_specs.py`, `db/tasks_repo.submit` | `integration/test_api.py::test_submit_and_read_back`, `unit/test_task_specs.py` | Tasks page; Scenario A |
| FR-02 | Batch submission, atomic | `routes/tasks.submit_batch`, `tasks_repo.submit_batch` | `test_api.py::test_batch_submission_and_summary`, `integration/test_db.py::test_batch_insert_is_atomic` | Tasks presets |
| FR-03 | Seven task types | `worker/handlers/cpu.py`, `io.py` | `unit/test_handlers.py` | Tasks page |
| FR-04 | Validated payloads, limits, no arbitrary code | `common/task_specs.py` (`extra="forbid"`, ranges, whitelists) | `unit/test_task_specs.py::test_invalid_payloads_are_rejected`, `test_unknown_task_type_is_rejected` | API docs |
| FR-05 | Idempotent submission (key) | unique index + `request_hash` (`tasks_repo.submit`) | `test_db.py::test_idempotent_submission_including_concurrent_duplicates`, `test_api.py::test_idempotency_key_header_and_body`, `system/test_e2e_flow.py::test_api_restart_keeps_committed_state` | Scenario G |
| FR-06 | No window where an accepted task vanishes | acknowledge after commit; queue = table | `system/test_e2e_flow.py` | Scenario F |
| FR-10 | Custom broker (not RabbitMQ/Celery) | `broker/app.py`, `scheduler.py` | `integration/test_broker.py` | Architecture page |
| FR-11 | Registration, capacity advertisement, capacity-aware assignment | `REGISTER`, `CLAIM(max_tasks)`, `plan_assignments` | `test_broker.py::test_capacity_is_never_exceeded` | Workers page |
| FR-12 | FIFO + fair load balancing | `plan_assignments` (least-utilised, round robin) | `unit/test_scheduler.py`, `test_broker.py::test_fifo_dispatch_order` | Scenario A (6/4/5 split) |
| FR-13 | Concurrent claims never double-assign | `Dispatcher.dispatch_cycle` (`FOR UPDATE SKIP LOCKED`) | `integration/test_scheduler_concurrency.py` | — |
| FR-14 | Attempt record + lease per assignment | `lifecycle.assign`, `task_attempts` | `test_broker.py::test_full_protocol_roundtrip` | task drawer |
| FR-15 | Acknowledgements; idempotent duplicate ack | `START`, `lifecycle.complete` duplicate branch | `test_broker.py::test_duplicate_complete_is_idempotent` | Scenario G |
| FR-16 | Fencing: only the current attempt may change the task | guarded updates in `db/lifecycle.py` | `test_broker.py::test_stale_attempt_cannot_overwrite_committed_result` | Scenario G |
| FR-20 | Lifecycle exactly as S7, enforced | `task_state_transitions` + trigger `tasks_enforce_transition` | `test_db.py::test_illegal_transitions_are_rejected_by_the_database` (23 cases), `test_state_machine_table_matches_specification` | task drawer transitions |
| FR-21 | Persistent records (tasks, attempts, workers, events, decisions, benchmarks) | `migrations/0001_initial_schema.sql` | `test_db.py::test_migrations_are_idempotent_and_recorded` | — |
| FR-22 | Complete attempt history | `task_attempts`, `task_transitions` | `test_db.py::test_transitions_are_logged_with_reasons` | Scenarios B, C |
| FR-23 | Survive restarts | stateless services + PostgreSQL volume | `system/test_broker_restart.py`, `system/test_e2e_flow.py::test_api_restart_keeps_committed_state` | Scenario F |
| FR-30 | Workers are independent processes over the network | `worker/runtime.py`, `agent/backends.py` | `system/test_fault_tolerance.py`, `system/test_autoscaling.py` (PIDs alive) | `docker ps` |
| FR-31 | Heartbeats, lease renewal, progress, results | `Worker.heartbeat_loop`, `_renew_loop`, `_report` | `test_broker.py::test_full_protocol_roundtrip` | Workers page progress bars |
| FR-32 | Survive broker unavailability, re-register when declared dead | retries with backoff; 410 → `ensure_registered` | `system/test_fault_tolerance.py::test_network_partitions_short_and_long`, `test_frozen_worker_…` | Scenario G |
| FR-33 | Graceful shutdown (drain) | `Worker.shutdown`, protocol `DRAIN`/`DEREGISTER` | `system/test_fault_tolerance.py::test_sigterm_drains_gracefully_…`, `test_broker.py::test_worker_lifecycle_messages` | Workers page "Stop" |
| FR-34 | ≥ 3 concurrent workers; configurable count | autoscaler min 3 / initial 3 | `system/test_e2e_flow.py::test_api_to_workers_end_to_end_with_parallelism` | Scenario A |
| FR-40 | Heartbeat + lease failure detection on DB time | `broker/recovery.py` | `integration/test_recovery.py` (7 tests) | Scenario B |
| FR-41 | Retries with backoff, bounded; terminal FAILED | `retry_policy.py`, `lifecycle.retry_or_fail` | `unit/test_retry_policy.py`, `test_broker.py::test_retry_with_backoff_then_terminal_failure`, `test_recovery.py::test_lost_attempts_exhaust_the_retry_budget` | Scenario C |
| FR-42 | Execution timeouts (worker + broker) | `executor.run_cpu` kill; recovery deadline step | `unit/test_executor.py`, `system/test_fault_tolerance.py::test_execution_timeout_…`, `test_recovery.py::test_execution_deadline_…` | — |
| FR-43 | Broker restart loses nothing; lease grace | `RecoveryLoop.on_leadership_acquired` | `test_recovery.py::test_restart_grace_extends_in_flight_leases`, `system/test_broker_restart.py` | Scenario F |
| FR-44 | Stale results cannot overwrite | fencing | `system/test_fault_tolerance.py::test_frozen_worker_cannot_overwrite_the_committed_result` | Scenario G |
| FR-50 | Autoscaler: measure, decide (sustained thresholds), act (min/max), cooldown | `autoscaler/policy.py`, `controller.py` | `unit/test_autoscaler_policy.py` (5 tests incl. anti-oscillation) | Scenario D; Experiments D, D2 |
| FR-51 | Scales real processes/containers via a controlled agent | `agent/app.py`, `backends.py` | `system/test_autoscaling.py` | `docker ps`; Scenario D |
| FR-52 | Scale-down drains idle workers, never kills busy ones (auto) | `Controller._pick_victims`, `_drain_and_stop` | `system/test_autoscaling.py` (0 failed) | Scenario E (0 interrupted) |
| FR-53 | Manual and auto modes; decisions recorded with reasons | `routes/scaling.py`, `scaling_decisions` | `test_api.py::test_scaling_controls_require_admin_and_are_validated` | Autoscaling page |
| FR-60 | Dashboard: 8 pages, live data via REST + WebSocket | `frontend/src/pages/*`, `api/websocket.py` | `integration/test_api_ws.py`, `frontend/e2e/dashboard.spec.ts`, Vitest | screenshots in `docs/screenshots/` |
| FR-61 | Metrics (counts, throughput, latency, wait, utilisation, retries, recovery delay) | `api/metrics.py`, `api/analytics.py` | `test_api.py::test_metrics_and_events` | Overview, Analytics |
| FR-62 | Structured events with filters | `system_events`, `events_repo.query`, Logs page | `test_api.py::test_metrics_and_events`, Playwright logs test | Logs page |
| FR-63 | Demo scenarios A–G + scoped reset | `api/demo.py`, `routes/demo.py` | `e2e/test_compose_stack.py` (A–G pass), `test_api.py::test_demo_controls_are_gated_and_reset_is_scoped` | Demo page |
| FR-64 | Destructive controls need demo mode + admin token | `api/deps.require_demo_admin` | `test_api.py::test_demo_mode_disabled_blocks_fault_injection`, `test_worker_controls` | Unlock dialog |
| FR-70 | Benchmark scripts A–D | `benchmarks/run_experiments.py` | executed (CSV present) | `benchmarks/results/*.csv` |
| FR-71 | Real CSVs + graphs + environment | `benchmarks/analyze.py` | — | `benchmarks/results/RESULTS.md`, `figures/` |
| NFR-05 | Portability (Docker Desktop, Linux, macOS) | compose, `.gitattributes`, PowerShell scripts | clean start-up test (Linux) | `FINAL_DELIVERY.md` |
| NFR-06 | Security (tokens, no DB creds on workers, socket isolation) | `common/http.tokens_equal`, compose | `test_broker.py::test_requires_cluster_token`, API auth tests | `TECHNICAL_DESIGN.md` §9 |
| NFR-10 | Honest semantics, no fabricated results | docs | — | `REPORT.md` §18, §24 |
