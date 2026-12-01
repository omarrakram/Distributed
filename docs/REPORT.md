# Distributed Task Queue with Fault Tolerance and Dynamic Worker Scaling

**Final project report — Distributed Systems**

Omar Akram (2023/01749) · Reem Abobakr (2023/01478) · Malak Mohamed (2023/02654) · Lama Hassan Ataturk (2023/00580) · Habiba Ahmed Mahmoud (2023/06098)

---

## 1. Abstract

We designed and implemented a distributed task-processing platform in which independent worker processes execute
tasks dispatched by a **custom broker**. PostgreSQL is the single authoritative store. Correctness under failure
rests on four mechanisms:

- **Leases** on database time with heartbeat-based failure detection;
- **Fencing tokens** (per-task attempt numbers) checked by guarded, transactional updates, so that only the
  current attempt can commit a result;
- A **trigger-enforced state machine** with a complete attempt history;
- **Idempotency keys** for submission.

An **autoscaler** starts and stops real worker containers through a worker-management agent, with hysteresis and
cooldowns. A React dashboard exposes the live system, and seven automated scenarios demonstrate distribution,
crash recovery, retry exhaustion, scale-up, scale-down, persistence and duplicate protection. 150 automated tests
pass, including multi-process tests with real SIGKILL, SIGSTOP and network partitions.

Measurements on a 4-vCPU host show:

- near-linear speedup for waiting-bound tasks (4.76× on 5 workers);
- speedup bounded by the cores for CPU-bound tasks (3.54× on 5 workers);
- crash detection in 9.3–9.9 s with every affected task recovered;
- a 40 % shorter completion time with autoscaling under sustained load, at about the same worker-seconds.

The system provides at-least-once execution with exactly one visible result. It does not claim exactly-once execution.

## 2. Introduction

Background job processing — image conversion, report generation, scientific computation, sending messages — is
usually delegated to task queues so that clients are not blocked and work can be spread across machines. The
interesting part is not *running* a task but **running it reliably when machines fail and load changes**. This
project, approved by the instructor as approach B of our proposal (slide 8), implements the core coordination
mechanisms ourselves instead of relying on RabbitMQ or Celery.

## 3. Problem statement

A single process executing tasks is both a throughput bottleneck and a single point of failure (proposal slide 2).
Spreading tasks over several workers raises the problems this project solves:

1. assign each task to exactly one available worker at a time, fairly, without races;
2. detect failed workers when failures look the same as slowness;
3. re-execute unfinished work without losing it or producing two different visible outcomes;
4. survive restarts of the coordinating services;
5. adapt the number of workers to demand without oscillating;
6. make all of this observable and measurable.

## 4. Objectives

From proposal slide 4:

- **Distribution:** ≥ 3 workers process independent tasks in parallel.
- **Reliability:** unfinished tasks recover after a crash.
- **Observability:** states, retries, results and worker activity are visible.
- **Scalability:** compare worker counts objectively.

The brief adds dynamic scaling with real processes, delivery semantics and idempotency, and a complete test and
evaluation programme.

## 5. Background and related work

- **Message brokers and task queues.** RabbitMQ (AMQP) and Celery deliver tasks with acknowledgements; Celery's
  `acks_late` gives at-least-once execution. Amazon SQS uses a *visibility timeout*: a received message becomes
  visible again if not deleted in time [8]. This is the same idea as our lease.
- **Queues in relational databases.** PostgreSQL's `SELECT … FOR UPDATE SKIP LOCKED` lets many consumers take
  disjoint rows without blocking each other [1]. Several job systems build on it.
- **Leases.** Gray and Cheriton introduced leases as time-bounded grants that make failure handling safe without
  waiting forever [4]. Chubby uses leases with a grace period after master fail-over [5]. We apply the same idea
  after a broker restart.
- **Fencing tokens.** A lease alone cannot prevent a paused process from acting after its lease expired. A
  monotonically increasing token checked by the storage layer can [6, 7].
- **Failure detectors.** In an asynchronous system, crashed and slow processes cannot be distinguished. Timeout
  detectors are *unreliable* and may wrongly suspect live processes [3].
- **Retries.** Exponential backoff with jitter avoids synchronised retry storms [9]. The draft IETF
  `Idempotency-Key` header makes retried POSTs safe [10].
- **Autoscaling.** The Kubernetes Horizontal Pod Autoscaler computes a desired replica count from a metric ratio
  and stabilises scale-down with a window (default 300 s) [11]. Speedup limits follow Amdahl's law [12].

## 6. System requirements

The complete list, with 34 functional and 10 non-functional requirements traced to the proposal slides, is in
`docs/REQUIREMENTS.md`. The resolved ambiguities are summarised in that file's table A1–A10. The most important
are: custom broker; `RETRY_WAIT → ASSIGNED` (not back to `PENDING`); every assignment counts as an attempt;
`fail_permanent` is retryable by default so that retry exhaustion can be demonstrated; and the autoscaler owns
worker capacity.

## 7. Architecture alternatives

| Option | Verdict | Reason |
|---|---|---|
| RabbitMQ/Celery (approach A) | rejected | core mechanisms would not be our code |
| In-memory custom broker with its own persistence | rejected | would need a write-ahead log and crash recovery of our own |
| **Custom broker + PostgreSQL as the authoritative queue** | **selected** | proven durability and atomicity; all scheduling, lease, recovery and scaling logic is ours |
| Raft-replicated broker | future work | out of scope (the proposal lists failover as an extension) |
| Push vs pull dispatch | hybrid | workers long-poll (capacity-aware back-pressure, no inbound connections); the broker decides the assignment |
| Raw TCP vs HTTP | HTTP/JSON | explicit, debuggable message schema; firewall friendly |

## 8. Final architecture

```mermaid
flowchart LR
    UI[Dashboard<br/>nginx :8080] -->|REST + WebSocket| API[API service :8000]
    API -->|SQL| DB[(PostgreSQL 16)]
    BROKER[Broker :8001<br/>scheduler + recovery] <-->|SQL, LISTEN/NOTIFY| DB
    W1[worker] & W2[worker] & W3[worker …] <-->|HTTP protocol| BROKER
    AS[Autoscaler<br/>leader-elected] -->|SQL| DB
    AS -->|HTTP| AGENT[Worker agent<br/>Docker socket]
    AS -->|drain| BROKER
    AGENT -. creates / stops / kills .-> W1 & W2 & W3
```

Each box is a separate process. The broker, API, autoscaler and agent are stateless apart from soft state.
Workers never connect to the database. Deployment is one `docker compose up --build` on one host; multi-host
deployment is described in `docs/MULTI_MACHINE.md`.

## 9. Component responsibilities

| Component | Responsibility | Main code |
|---|---|---|
| API | validate, assign ids, idempotent submit, queries, scaling config, WebSocket, demo scenarios | `dtq/api` |
| Broker | worker registry, capacity-aware fair dispatch, leases, acknowledgements, fenced results | `dtq/broker/app.py`, `scheduler.py` |
| Recovery | suspect/dead detection, lease expiry, deadlines, retries, restart grace | `dtq/broker/recovery.py` |
| Workers | register, heartbeat, claim, execute (child processes), renew, report, drain | `dtq/worker` |
| Database | schema, state machine, attempts, idempotency, migrations | `migrations/`, `dtq/db` |
| Agent | start/stop/kill/pause real worker containers or processes (bounded) | `dtq/agent` |
| Autoscaler | measure → decide → act → wait; decisions log | `dtq/autoscaler` |
| Dashboard | 8 live pages | `frontend/` |

## 10. Communication protocols

Workers and broker exchange JSON messages over HTTP (`docs/API_CONTRACTS.md` §2):

- REGISTER (returns the timing configuration);
- HEARTBEAT (returns revoked attempts, or 410 if the incarnation is dead);
- CLAIM (long-poll, at most the number of free slots);
- START (acknowledges an assignment), RENEW (lease plus progress), COMPLETE, FAIL;
- DRAIN, DEREGISTER.

Every task-mutating message carries the fencing pair `(attempt_id, fencing_token)`. HTTP status codes carry
protocol meaning: 409 stale or draining, 410 gone, 413 result too large, 5xx retry. Inside the control plane,
PostgreSQL LISTEN/NOTIFY wakes the broker (`dtq_tasks`) and the WebSocket pump (`dtq_events`). Notifications are
only hints; periodic ticks guarantee progress.

```mermaid
sequenceDiagram
    participant W1 as Worker 1
    participant B as Broker
    participant DB as PostgreSQL
    participant W2 as Worker 2
    W1->>B: CLAIM (free = 1)
    B->>DB: SKIP LOCKED → ASSIGNED (attempt 1, token 1)
    B-->>W1: assignment
    W1->>B: START / RENEW …
    Note over W1: crash (SIGKILL)
    B->>DB: no heartbeat 10 s → DEAD; attempt 1 LOST → RETRY_WAIT
    W2->>B: CLAIM
    B->>DB: RETRY_WAIT → ASSIGNED (attempt 2, token 2)
    W2->>B: START / COMPLETE (token 2)
    B->>DB: COMPLETED + result (one transaction)
```

## 11. Database design

`docs/DATABASE_DESIGN.md` contains the ER diagram. The main tables are:

- `tasks` — the persistent queue and current state;
- `task_attempts` — one row per assignment, unique `(task_id, attempt_no)`;
- `workers` — one row per incarnation;
- `task_state_transitions` and `task_transitions` — the allowed edges and the audit trail;
- `system_events`;
- autoscaling tables: config, state, decisions, commands and samples;
- `benchmark_runs` and `demo_runs`.

Invariants are CHECK constraints, for example:

- `ASSIGNED/RUNNING ⇒ owner, attempt and lease`;
- `COMPLETED ⇔ result`;
- `attempt_count ≤ max_attempts`;
- `PENDING ⇒ never attempted`.

Partial indexes support dispatch (`(priority DESC, seq) WHERE status IN ('PENDING','RETRY_WAIT')`) and lease
scans. Migrations are plain SQL, checksummed, and applied under an advisory lock.

## 12. Task state machine

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> ASSIGNED: dispatch
    ASSIGNED --> RUNNING: START ack
    RUNNING --> COMPLETED: fenced commit
    ASSIGNED --> RETRY_WAIT: ack timeout / dead / released
    RUNNING --> RETRY_WAIT: lease expired / dead / timeout / error
    RETRY_WAIT --> ASSIGNED: backoff elapsed
    RETRY_WAIT --> FAILED: attempts exhausted / non-retryable
```

The seven edges are rows of `task_state_transitions`. A `BEFORE UPDATE` trigger rejects all others (SQLSTATE
`DT001`); a test tries all 23 illegal pairs. An `AFTER` trigger records every transition with its reason. When a
failure exhausts the attempts, `RETRY_WAIT → FAILED` is executed in the same transaction, so no task is stranded.

## 13. Scheduling algorithm

Tasks are ordered FIFO by submission sequence, with an optional integer priority. Each dispatch cycle batches all
waiting claims and assigns each task to the waiting worker with the lowest projected utilisation
`(active + planned) / capacity`. Ties go to the least-recently-assigned worker (round robin), never beyond its free
slots (`plan_assignments`, a pure function with unit tests). Workers only claim when they have free capacity, so
the system has natural back-pressure. Scenario A shows 15 tasks spread 6/4/5 over three workers with up to six
running simultaneously.

## 14. Distributed coordination

1. **Atomic claims:** one transaction locks the claimants' worker rows (ordered, so no deadlock) and up to Σ free
   slots tasks with `FOR UPDATE SKIP LOCKED`, assigns them with guarded updates, commits, and only then answers
   the HTTP requests. A test runs 20 concurrent dispatchers over 200 tasks and 40 workers: no task assigned twice,
   no worker over capacity.
2. **Leases** (assignment acknowledgement 10 s, execution 15 s, renewed every 5 s) bound ownership. They are
   evaluated on the database clock.
3. **Fencing:** every state change requires the current `(attempt_id, attempt_count)`. Ownership ends only when
   recovery reassigns the task, and the token makes the late writer's update match nothing.
4. **Leader election** for singleton loops (recovery, autoscaler) uses PostgreSQL session advisory locks.
5. **Change notification:** LISTEN/NOTIFY, with polling as a safety net.

## 15. Worker management

The agent is the only component allowed to manage worker processes. It has two backends:

- **Docker:** containers created from the same image on the `dtq-net` network, with labels, optional CPU and
  memory limits, and `init`.
- **Process:** OS processes in their own process groups.

Its operations are start (bounded by a hard cap), graceful stop (SIGTERM, so the worker drains), kill (SIGKILL) and
pause (SIGSTOP or cgroup freeze), plus adoption of existing containers after an agent restart. Graceful drain:
the worker stops claiming, finishes running tasks within 30 s, releases any leftovers for immediate retry,
deregisters and exits with code 0. A worker can also be drained remotely through the protocol: when the broker
marks it `DRAINING`, the worker sees this in its heartbeat response.

## 16. Fault detection

Workers heartbeat every 2 s. After 6 s of silence a worker is `SUSPECT`: it gets no new work, but nothing is revoked.
This acknowledges that a missing heartbeat may only be network delay (slide 11). A later heartbeat clears the
suspicion and logs `worker.recovered`. After 10 s the worker is `DEAD`, and its tasks are recovered immediately.
Independently, any lease not renewed in time and any task past its execution deadline are recovered. The
timeouts trade detection speed against false suspicions [3]; false suspicions cost a duplicate execution but
never correctness.

## 17. Recovery mechanisms

Every recovered or failed attempt moves the task to `RETRY_WAIT` with `available_at = now() + backoff`, where
`backoff = min(30 s, 1 s · 2^(n−1)) ± 10 %`. When attempts are exhausted the same transaction moves it to
`FAILED`. The broker treats its own restart as a recovery event: the new recovery leader extends all active
leases by one lease period (grace) so that workers, which could not renew while the broker was down, are not
falsely recovered. In tests, SIGKILLing the broker mid-run and restarting it completes all 8 tasks. In
Scenario F, restarting the real broker container left all committed results unchanged, and no in-flight task
needed another attempt. The failure matrix with tests is in `docs/RECOVERY.md`.

## 18. Delivery guarantees and idempotency

- **Submission:** exactly one task per idempotency key (unique index + request hash; replay returns 200 +
  `Idempotent-Replayed: true`; a reused key with a different body returns 409; 20 concurrent duplicates → 1 row).
- **Execution:** at-least-once and bounded by `max_attempts`. A task may execute twice when a worker crashes after
  computing but before reporting, or when a slow worker is wrongly declared dead.
- **Visible result:** exactly once. A single guarded `UPDATE … WHERE status='RUNNING' AND current_attempt_id=$a
  AND attempt_count=$t` writes the result. A duplicate COMPLETE from the same attempt returns `duplicate` and has
  no effect (slide 12's "result saved but acknowledgement lost" case). A COMPLETE from an older attempt returns
  409. Scenario G demonstrates all three with a real frozen worker.
- **Not claimed:** exactly-once execution, which would need idempotent side effects in the outside world.

## 19. Dynamic worker scaling

```mermaid
flowchart TD
    M[MEASURE: queue depth, utilisation,<br/>idle workers, managed processes] --> D{DECIDE}
    D -->|manual| T[desired = target]
    D -->|backlog/worker ≥ 2 ∧ util ≥ 75 %<br/>for 6 s, cooldown over| U[desired + 1 ≤ max]
    D -->|no backlog ∧ util ≤ 25 % ∧ idle<br/>for 20 s, cooldown over| L[desired − 1 ≥ min]
    D -->|otherwise| H[hold + reason]
    T & U & L & H --> R[RECONCILE via agent:<br/>start ≤ 2 workers or drain an idle worker]
    R --> W[WAIT interval]
    W --> M
```

The policy is a pure function and is unit-tested, including an oscillating load that must cause no action. The
controller counts processes rather than registrations, so it never starts the same worker twice; it removes only
idle workers in automatic mode, and replaces crashed workers (`replace`). Every decision and its reason is stored
in `scaling_decisions`. Scenarios D/E scaled 3 → 7 → 3 real containers with no interrupted tasks.

## 20. Frontend and observability

Eight dashboard pages:

- **Overview:** KPIs, small-multiple time series, component health, live events.
- **Architecture:** live SVG topology with animated task traffic and broker internals.
- **Tasks:** typed submission, batches, filters, and a drawer with result, attempts, transitions and events.
- **Workers:** heartbeat age, slots, current tasks, stop, kill, freeze.
- **Autoscaling:** mode, live sustain timers, policy editor, capacity-versus-demand charts, decisions.
- **Analytics:** throughput, latency, queue wait, per-type statistics, utilisation, retries, recovery delays,
  recorded experiments.
- **System logs:** filters and live tail.
- **Demo:** scenarios A–G with live step logs.

Data comes from REST and a WebSocket (events, metrics, workers, scaling) that reconnects with backoff and back-fills
from REST. Charts use a categorical palette validated for colour-vision deficiency on the dark surface and never
use dual axes. All services write structured JSON logs.

## 21. Implementation details

Backend: Python 3.12, FastAPI, asyncpg, Pydantic v2, httpx, the Docker SDK and Pillow, all pinned in
`backend/requirements.txt`. Frontend: React 18, TypeScript, Vite, Tailwind 3, TanStack Query and Recharts, all
pinned. Deployment: one backend image used in every role (`python -m dtq <role>`), an nginx-served frontend, and
Docker Compose with health checks and a one-shot migration job.

Task handlers:

- segmented prime sieve (verified against π(10⁶) = 78 498);
- seeded matrix multiplication;
- whitelisted Pillow image pipeline;
- iterated SHA-256;
- delay;
- transient and permanent failures.

All handlers are validated by typed specifications with hard limits. CPU handlers run in forkserver child
processes with an address-space limit, and are killed on timeout or lease loss.

## 22. Testing methodology

The strategy (`docs/TESTING_STRATEGY.md`) uses real infrastructure throughout:

| Layer | Tests | What they cover |
|---|---|---|
| Unit | 48 | specs, handler correctness, executor kill/timeout, backoff, scheduler policy, autoscaler policy, config |
| Database integration | 31 | migrations, all 23 illegal transitions, constraints, transition logging, idempotency, atomic batches |
| Broker integration | 12 | protocol, FIFO, capacity, duplicate/stale handling, retries, redelivery, revocation |
| Recovery integration | 7 | suspect/dead, false suspicion, ack timeout, lease expiry, deadline, exhaustion, restart grace |
| Concurrency | 1 | 20 dispatchers racing over 200 tasks |
| API + WebSocket | 14 | validation, idempotency, batches, filters, auth, demo gating, live WebSocket |
| System | 9 | separate OS processes: end-to-end parallelism, SIGKILL, SIGSTOP, partitions via a TCP proxy, timeout, SIGTERM drain, broker crash, API restart, autoscaling real processes |
| E2E (compose) | 8 | stack health + scenarios A–G on Docker |
| Frontend | 13 Vitest + 7 Playwright | helpers, components, the real dashboard in Chromium |

Results: **all 150 pass** (summary in `FINAL_DELIVERY.md` §3; `scripts/run_tests.sh` writes the full logs). Tests found real bugs that were fixed:

- PostgreSQL ≥ 14 `EXTRACT` returns `numeric`, which broke time arithmetic in the autoscaler;
- a missing `timestamptz` cast;
- a demo-seed default;
- an imprecise 409 reason;
- a React effect that returned the Promise from `scrollIntoView`.

## 23. Experimental evaluation

Method in `docs/EVALUATION.md`. All runs used the Docker deployment on one VM (Intel Xeon 2.1 GHz, 4 vCPUs,
15.7 GiB RAM, Docker 29.9.3), drove the system through the public API only, and measured from task timestamps
written by the system. Experiments A and B used 3 trials; C, D and D2 used 2.

## 24. Results and discussion

All values come from `benchmarks/results/RESULTS.md` (generated from CSVs).

**Experiment A — scalability (24 tasks per run):**

| Workers | 1 | 2 | 3 | 5 |
|---|---|---|---|---|
| Waiting-bound speedup (efficiency) | 1.00 | 2.00 (1.00) | 3.00 (1.00) | 4.76 (0.95) |
| CPU-bound speedup (efficiency) | 1.00 | 1.93 (0.97) | 2.95 (0.98) | 3.54 (0.71) |
| CPU-bound throughput (tasks/s) | 1.16 | 2.23 | 3.41 | 4.09 |

Waiting-bound work scales almost perfectly. CPU-bound work scales linearly until it meets the host's 4 vCPUs,
which are shared with PostgreSQL and the broker. At 5 workers, per-task execution time grows from 0.85 s to
1.15 s — the limitation predicted in proposal slide 14. This is *local process scaling*; genuine horizontal CPU
scaling needs more machines.

**Experiment B — fault injection:**
- In 3/3 trials the killed worker's task was recovered and all 9 tasks completed; no task failed.
- Mean detection delay was 9.62 s, matching the 10 s dead timeout minus the time since the last heartbeat.
- The task restarted on another worker 14.3 s after the kill on average. That figure includes detection, the 1 s
  backoff, and waiting for a free slot, since all workers were busy.

**Experiment C — workload growth (3 workers):** throughput saturates at about 11 tasks/s. Mean queue waiting time
grows from 0.46 s (10 tasks) to 8.87 s (200 tasks), with a maximum queue depth of 164. PostgreSQL CPU stays below
10 %. Under fixed capacity, extra load becomes waiting time, as Little's law predicts.

**Experiments D and D2 — fixed versus automatic capacity:**
- **Short bursts (D):** autoscaling helped little (−5 % completion time, −14 % p95 latency, +14 % worker-seconds).
  Each burst drained faster than the controller's 6 s sustain window plus cooldown, so it reached only 4 workers.
- **Sustained load (D2):** it reached 7 workers and cut completion time by 40 % (55.0 s → 33.1 s) and p95 latency
  by 40 %, for only 2 % more worker-seconds.
- This is the expected trade-off between responsiveness and stability: the controller is deliberately
  conservative to avoid oscillation.

## 25. Limitations

- **PostgreSQL is a single point of failure.** Committed data is durable, but the system stops while the database
  is down. Database HA is not implemented.
- **One broker by default.** Running several is safe, because claims and recovery are coordinated, but it is not
  failover-tested.
- **False suspicions cause duplicate executions.** This is acceptable because handlers are deterministic and side
  effects external to the system are out of scope.
- **Evaluated on a single 4-vCPU host.** Multi-machine deployment is supported and documented but not measured.
- **Docker Desktop on Windows** was not available for testing; portability measures are in place (LF line
  endings, Python entrypoints, the socket path and configurable ports).
- **Security is token-based** shared secrets, without TLS between components; this is suitable for a trusted
  network.
- **The autoscaler uses step changes,** which react slowly to very short bursts.

## 26. Future improvements

- Broker replication with consensus (Raft) and PostgreSQL streaming replication with automatic failover.
- Proportional scaling (HPA-style), predictive scaling, and per-task-type queues and routing.
- TLS and mutual authentication between components; per-user API keys.
- Priority classes with ageing; delayed and scheduled tasks; task cancellation; result storage outside the database.
- Real multi-machine benchmarks and chaos testing (random kills and partitions) at scale.

## 27. Conclusion

The project meets the proposal's objectives with a genuinely distributed system: independent processes, an
explicit protocol, and a broker whose coordination mechanisms — atomic claims, leases, fencing, failure
detection, bounded retries and leader election — are our own code and are each backed by automated tests and
demonstrable scenarios. Its central lesson matches slide 12: retries make a system useful and duplicates are
unavoidable, so correctness must come from fencing and transactional commits rather than from hoping that
failures are detected perfectly.

## 28. References

1. PostgreSQL Global Development Group. *SELECT — The Locking Clause (FOR UPDATE … SKIP LOCKED)*, PostgreSQL 16 documentation. https://www.postgresql.org/docs/16/sql-select.html
2. PostgreSQL Global Development Group. *NOTIFY*, *LISTEN* and *Advisory Locks*, PostgreSQL 16 documentation. https://www.postgresql.org/docs/16/sql-notify.html ; https://www.postgresql.org/docs/16/explicit-locking.html
3. T. D. Chandra and S. Toueg. "Unreliable failure detectors for reliable distributed systems." *Journal of the ACM* 43(2), 1996. doi:10.1145/226643.226647
4. C. Gray and D. Cheriton. "Leases: an efficient fault-tolerant mechanism for distributed file cache consistency." *SOSP '89*. doi:10.1145/74850.74870
5. M. Burrows. "The Chubby lock service for loosely-coupled distributed systems." *OSDI '06*, USENIX, 2006.
6. M. Kleppmann. "How to do distributed locking." 2016. https://martin.kleppmann.com/2016/02/08/how-to-do-distributed-locking.html
7. M. Kleppmann. *Designing Data-Intensive Applications.* O'Reilly, 2017 (Ch. 8–9).
8. Amazon Web Services. *Amazon SQS visibility timeout.* https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-visibility-timeout.html
9. M. Brooker. "Exponential Backoff And Jitter." AWS Architecture Blog, 2015. https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/
10. J. Jena and S. Dalal. *The Idempotency-Key HTTP Header Field*, IETF Internet-Draft draft-ietf-httpapi-idempotency-key-header (expired draft). https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/
11. Kubernetes documentation. *Horizontal Pod Autoscaling.* https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/
12. G. M. Amdahl. "Validity of the single processor approach to achieving large scale computing capabilities." *AFIPS Spring Joint Computer Conference*, 1967. doi:10.1145/1465482.1465560
13. A. S. Tanenbaum and M. van Steen. *Distributed Systems* (3rd ed.), 2017.
14. FastAPI, asyncpg and Docker Engine API documentation (versions pinned in the repository).

---

## Appendix A — Running without Docker

Requirements: PostgreSQL ≥ 13, Python 3.12, Node 22 (only for the dashboard).

1. Create a database and apply the migrations:

   ```bash
   export DTQ_DATABASE_URL=postgresql://dtq:dtq@localhost:5432/dtq
   ```

   ```bash
   cd backend && pip install -r requirements.txt && python -m dtq migrate
   ```

2. Start the components in separate terminals:

   ```bash
   DTQ_PORT=8001 python -m dtq broker
   ```

   ```bash
   DTQ_PORT=8003 DTQ_AGENT_BACKEND=process DTQ_WORKER_BROKER_URL=http://localhost:8001 python -m dtq agent
   ```

   ```bash
   DTQ_PORT=8000 DTQ_BROKER_URL=http://localhost:8001 DTQ_AGENT_URLS=http://localhost:8003 python -m dtq api
   ```

   ```bash
   DTQ_BROKER_URL=http://localhost:8001 DTQ_AGENT_URLS=http://localhost:8003 python -m dtq autoscaler
   ```

3. Start the dashboard:

   ```bash
   cd frontend && npm ci && npm run dev
   ```

   Open http://localhost:5173 (it proxies to the API on :8000).

## Appendix B — Document map

Requirements `docs/REQUIREMENTS.md`, architecture `docs/ARCHITECTURE.md`, design `docs/TECHNICAL_DESIGN.md`,
database `docs/DATABASE_DESIGN.md`, protocol `docs/API_CONTRACTS.md`, recovery `docs/RECOVERY.md`, evaluation
`docs/EVALUATION.md`, results `benchmarks/results/RESULTS.md`, demo `docs/DEMO_SCRIPT.md`, traceability
`docs/TRACEABILITY_MATRIX.md`, audit `docs/AUDIT_REPORT.md`. Responsibilities: Appendix C.

## Appendix C — Development process and responsibilities

**Responsibilities.** Each member reviews, tests and submits one part of the system under their own GitHub account.
The parts are merged in dependency order (stages 1–7):

| Member | Area | Stages |
|---|---|---|
| Omar Akram (2023/01749) | architecture, shared protocol and configuration, deployment, public API, demo scenarios, end-to-end tests, report | 1, 7 |
| Lama Hassan Ataturk (2023/00580) | schema, migrations, lifecycle state machine, fenced transitions, idempotency | 2 |
| Malak Mohamed (2023/02654) | worker runtime, task handlers, failure detection, recovery, retries | 3, 5 |
| Reem Abobakr (2023/01478) | broker, scheduling, atomic claims, leases, leader election | 4 |
| Habiba Ahmed Mahmoud (2023/06098) | worker agent, autoscaler, dashboard, analytics, evaluation | 6 |

Every member is expected to explain their own part (`docs/study-guides/`) and the system as a whole.
