# Shared guide — the whole system, end to end

Read this first. Every team member must be able to explain this page without notes. The per-member guides
(`01_OMAR.md` … `05_HABIBA.md`) then go deep into one component each.

## 1. The one-paragraph pitch

We built a distributed task queue. Clients submit tasks to an **API** that validates them and stores them in
**PostgreSQL**. A **custom broker** hands tasks to **independent worker processes** that ask for work (long-poll),
execute it and report back. Workers send **heartbeats** and hold time-limited **leases** on their tasks; if a
worker dies, the broker notices, puts the task back into `RETRY_WAIT` and gives it to another worker.
**Fencing tokens** make sure a late or revived worker can never overwrite the committed result. An **autoscaler**
watches the backlog and starts or stops real worker containers through a **worker agent**. A **dashboard**
shows everything live.

## 2. Follow one task through the system

1. **Submit** — `POST /api/v1/tasks` (`dtq/api/routes/tasks.py`). The payload is validated against the typed spec
   (`dtq/common/task_specs.py`), and the task is inserted as `PENDING` in one transaction (`dtq/db/tasks_repo.py`).
   The client gets `201` only after commit. A trigger sends `NOTIFY dtq_tasks`.
2. **Wait** — the task waits in the `tasks` table, which *is* the persistent queue (FIFO by `seq`).
3. **Assign** — a worker with a free slot long-polls `POST /v1/workers/{id}/claim`. The broker's dispatcher
   (`dtq/broker/scheduler.py`) wakes up, locks the waiting workers' rows, picks up to Σ free slots tasks with
   `FOR UPDATE SKIP LOCKED`, and gives each task to the least-utilised worker (round-robin on ties). The task
   becomes `ASSIGNED`; an attempt row is created; the fencing token (`attempt_count`) increases; a short lease starts.
4. **Acknowledge** — the worker calls `START` and the task becomes `RUNNING` with a 15 s lease.
5. **Execute** — CPU tasks run in a separate child process; waiting tasks run as coroutines. Every 5 s the worker
   calls `RENEW` (extends the lease, reports progress). Every 2 s it sends a heartbeat.
6. **Commit** — the worker calls `COMPLETE`. One guarded SQL `UPDATE` sets `COMPLETED` and the result, but only
   if the attempt id and fencing token are still current.
7. **Observe** — every step writes `task_transitions` (trigger) and `system_events` rows. The API streams them
   over WebSocket to the dashboard.

## 3. What happens when things go wrong

| If… | then… | because of… |
|---|---|---|
| the worker crashes | after 10 s without heartbeat it is `DEAD`, the attempt is `LOST`, and the task goes to `RETRY_WAIT` → another worker | `dtq/broker/recovery.py` |
| the worker is only slow or partitioned | it may be declared dead and its task re-executed; its late result gets **409** | fencing in `dtq/db/lifecycle.py` |
| the task throws an error | `FAIL` → retry after 1 s, 2 s, 4 s … up to `max_attempts`, then `FAILED` | `retry_or_fail`, `retry_policy.py` |
| the task runs too long | the worker kills the child process; the broker deadline is the backup | `executor.py`, recovery step 4 |
| the broker crashes | nothing is lost (all state is in PostgreSQL); workers retry; the new leader extends leases | restart grace |
| the API crashes | it is stateless; clients retry with an `Idempotency-Key` | unique index on the key |
| two workers grab the same task | impossible: row locks + guarded updates + trigger + unique attempt number | dispatcher transaction |
| a COMPLETE is sent twice | the second gets `duplicate` and nothing changes | `lifecycle.complete` |

## 4. Delivery guarantees (proposal slide 12) — memorise this

- **At-least-once execution:** a task can run more than once (crash after execution, false suspicion).
- **Bounded:** at most `max_attempts` attempts (default 3).
- **Exactly one visible result:** only the attempt holding the current fencing token can commit; constraints allow one result.
- **Idempotent submission:** the same `Idempotency-Key` returns the same task.
- **Not claimed:** exactly-once execution.

## 5. Theory → code → test (slide 10)

| Concept | Code | Test / demo |
|---|---|---|
| Concurrency | separate worker processes; child processes for CPU tasks | Scenario A; Experiment A |
| Message passing | HTTP/JSON protocol (`dtq/common/protocol.py`) | `tests/integration/test_broker.py` |
| Load balancing | `plan_assignments` (least-utilised, round robin) | `tests/unit/test_scheduler.py` |
| Coordination | `SKIP LOCKED`, leases, fencing, advisory-lock leader election | `test_scheduler_concurrency.py` |
| Persistence | PostgreSQL + migrations + trigger-enforced state machine | `test_db.py`, Scenario F |
| Fault tolerance | heartbeats, leases, retries, restart grace | `test_recovery.py`, `system/test_fault_tolerance.py`, Scenarios B, C, G |
| Scaling | autoscaler policy + agent | `test_autoscaler_policy.py`, `system/test_autoscaling.py`, Scenarios D, E |

## 6. Key numbers (defaults)

| Parameter | Value |
|---|---|
| Heartbeat interval | 2 s |
| Suspect after | 6 s |
| Dead after | 10 s |
| Lease | 15 s, renewed every 5 s |
| Assignment acknowledgement timeout | 10 s |
| Retry backoff | 1 s · 2^(n−1), capped at 30 s, ±10 % jitter |
| `max_attempts` | 3 |
| Workers | min 3, max 8, initial 3 |
| Slots per worker | 2 |
| Scale up | backlog ≥ 2 per worker and utilisation ≥ 75 %, sustained 6 s |
| Scale down | no backlog, utilisation ≤ 25 %, an idle worker, sustained 20 s |
| Cooldown | 15 s |

## 7. Measured results (see `benchmarks/results/RESULTS.md`)

- **Waiting-bound tasks** scale almost linearly (≈ 4.8× on 5 workers).
- **CPU-bound tasks** scale linearly up to 3 workers. They reach ≈ 3.5× on 5, because the host has 4 vCPUs shared with
  PostgreSQL and the broker.
- **Fault injection:** a killed worker is detected after ≈ 9–10 s (the dead timeout). All affected tasks complete.
- **Workload growth:** throughput stays flat at capacity while queue waiting time grows linearly.
- **Autoscaling:** a small gain for short bursts (the controller reacts more slowly than a burst lasts). For
  sustained load, see the D2 results.

## 8. Five questions everyone must answer

1. *Why PostgreSQL instead of an in-memory queue?* Durability and atomic transactions. The broker can crash
   without losing tasks, and correctness rests on a proven engine instead of our own write-ahead log.
2. *Why pull (workers ask) instead of push?* Workers know their own free capacity (back-pressure); no inbound
   connections to workers are needed (NAT and firewalls); the broker still decides which task goes where.
3. *What is a fencing token?* The task's attempt number, sent with every message. The database only accepts
   writes carrying the current number, so a stale attempt matches zero rows.
4. *Why can a task run twice, and why is that acceptable?* Failure detection over a network is unreliable. We
   accept duplicate execution (handlers are deterministic and side-effect free) but never a duplicate result.
5. *What does the autoscaler actually do?* It starts and stops real containers through the agent's API, which
   uses the Docker Engine API. It never just changes a number.
