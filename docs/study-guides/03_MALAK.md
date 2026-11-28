# Study guide — Malak Mohamed (2023/02654): Workers and recovery logic

## 1. Relevant source files

| File | What it is |
|---|---|
| `backend/dtq/worker/runtime.py` | the worker process: registration, heartbeat loop, claim loop, execute/renew/report, graceful drain |
| `backend/dtq/worker/client.py` | broker protocol client; maps 409 → `StaleError`, 410 → `GoneError`, 5xx/transport → retry |
| `backend/dtq/worker/executor.py` | runs handlers: CPU in a killable child process (forkserver, `RLIMIT_AS`), waiting tasks as coroutines, timeouts |
| `backend/dtq/worker/errors.py` | `TaskError`, `TaskTimeout`, `HandlerCrashed`, `ExecContext` |
| `backend/dtq/worker/handlers/cpu.py`, `io.py` | the 7 task handlers |
| `backend/dtq/broker/recovery.py` | failure detection + recovery loop (suspect, dead, lease expiry, deadline, restart grace) |
| `backend/dtq/broker/retry_policy.py` | exponential backoff with jitter |
| `backend/tests/unit/test_handlers.py`, `test_executor.py`, `test_retry_policy.py` | handler correctness, child-process kill, backoff |
| `backend/tests/integration/test_recovery.py` | suspect/dead/lease/deadline/exhaustion/restart grace against a real broker + DB |
| `backend/tests/system/test_fault_tolerance.py` | SIGKILL, SIGSTOP, TCP-proxy partitions, timeouts, SIGTERM drain with real processes |
| `docs/RECOVERY.md` | failure matrix |

## 2. Responsibilities

Workers *execute jobs and report the outcome* (slide 6) and the recovery logic *times out and re-delivers
unfinished tasks*. You make sure that a crash, a freeze, a partition, an exception or a timeout never loses a
task and never produces two visible results.

## 3. Key implementation decisions

1. **CPU tasks run in a child process per task** (forkserver start method). The worker's event loop stays
   responsive (heartbeats keep flowing), and a task can be killed on timeout or lease loss. Threads cannot be
   killed in Python; processes can.
2. **Waiting-bound tasks run as coroutines** — cheap and immediately cancellable.
3. **Timing comes from the broker** (REGISTER response), so heartbeat and lease settings live in one place.
4. **Two independent failure detectors:** worker heartbeats (liveness of the process) and per-task leases
   (progress of each task). A worker can be alive while a task is stuck, or a task can be fine while the worker
   is partitioned.
5. **Suspect before dead:** a missing heartbeat only *suggests* failure (slide 11). SUSPECT stops new
   assignments; only DEAD revokes work.
6. **Re-registration after being declared dead:** a revived worker gets a new incarnation id. Its old attempts are fenced.
7. **Releasing work on shutdown** (`FAIL WORKER_SHUTDOWN`, retried without backoff) instead of waiting for lease expiry.

## 4. Important algorithms

**Worker loops** (`runtime.py`):
```
heartbeat_loop: every 2 s → HEARTBEAT(state, held attempts)
    revoked ids → cancel those tasks; status DRAINING → graceful stop; 410 → re-register
claim_loop: wait for a free slot → CLAIM(max_tasks=free, wait=20 s) → spawn _run_task per assignment
_run_task: START → [renew every lease/3; 409 → cancel] → execute → COMPLETE/FAIL (retry on transport errors)
```

**Executor:** start the child with a pipe → poll the pipe every 250 ms (in a thread, to stay portable) →
`progress` / `result` / `error` messages; EOF with no result → `HandlerCrashed`; deadline passed → `TaskTimeout`
(the `finally` block SIGKILLs the child).

**Recovery cycle** (every 1 s, leader only):
```
UPDATE workers → SUSPECT   where ACTIVE and heartbeat age > 6 s
UPDATE workers → DEAD      where live and heartbeat age > 10 s; recover their tasks (WORKER_DEAD)
SELECT tasks with expired lease FOR UPDATE SKIP LOCKED → LOST (LEASE_EXPIRED / ASSIGN_ACK_TIMEOUT)
SELECT RUNNING tasks past started_at + timeout + grace → TIMED_OUT (DEADLINE_EXCEEDED)
each recovered task → retry_or_fail(backoff(n)) → RETRY_WAIT or FAILED
```

**Backoff:** `delay(n) = min(30, 1·2^(n−1)) · (1 + U(−0.1, 0.1))` — exponential growth spreads retries;
jitter de-synchronises tasks that failed together (Brooker, AWS 2015).

## 5. Communication with other components

| Peer | Interface |
|---|---|
| Broker | the protocol (REGISTER, HEARTBEAT, CLAIM, START, RENEW, COMPLETE, FAIL, DRAIN, DEREGISTER) |
| Lifecycle (Lama) | recovery calls `lifecycle.recover` / `retry_or_fail`; the broker's FAIL route calls `lifecycle.fail` |
| Dispatcher (Reem) | recovery calls `dispatcher.wake()` when tasks become eligible again |
| Agent (Habiba) | starts the worker (env: broker URL, token, name, capacity); sends SIGTERM (drain) / SIGKILL / SIGSTOP |

## 6. Theory

- **Failure models:** crash-stop vs crash-recovery vs omission vs Byzantine (we handle the first three).
- **Unreliable failure detectors** (Chandra & Toueg 1996): with asynchrony you cannot tell slow from dead;
  timeouts trade detection speed against false suspicion.
- **Leases + fencing tokens** (Gray & Cheriton 1989; Kleppmann 2016): leases give liveness, fencing gives safety.
- **At-least-once delivery** with bounded retries; **exactly-once effect** through fenced commits.
- **Exponential backoff with jitter;** the thundering herd.

## 7. Failure scenarios (all tested — see `docs/RECOVERY.md`)

Crash before, during and after execution; unresponsive (SIGSTOP) worker; short and long partition (TCP
proxy); handler exception; timeout; retry exhaustion; graceful stop; broker restart.

## 8. Demonstration responsibilities

Scenario B (kill a busy worker; explain SUSPECT → DEAD → LOST → RETRY_WAIT → re-execution) and Scenario C
(bounded retries with growing backoff). Explain the attempt history in the task drawer.

## 9. Code walkthrough

### 9.1 `worker/runtime.py`
`Worker.run()` registers (retrying until the broker answers), starts the heartbeat and claim tasks, then waits
for `_stop` (SIGTERM). `ensure_registered(stale_id=…)` uses a lock so the heartbeat and claim loops never
register twice. In `_run_task`, a `CancelledError` with `cancel_reason == "shutdown"` becomes a
`FAIL(WORKER_SHUTDOWN)`; any other cancel reason (lease lost) reports nothing, because the task is no longer
ours. `_report` retries on transport errors forever (until shutdown abandons it). A 409 there means our result
is stale: it is logged and dropped.

### 9.2 `worker/executor.py`
`mp_context()` picks forkserver on Linux, preloading the handler modules, and spawn elsewhere. `_child_main`
sets `RLIMIT_AS`, validates the payload again, runs the handler, and sends `("result", …)` or
`("error", type, msg, retryable)`. `run_cpu` polls with `asyncio.to_thread(conn.poll, 0.25)`, so the event loop
is never blocked.

### 9.3 `broker/recovery.py`
Each step is its own transaction. Recovered tasks are locked with `FOR UPDATE SKIP LOCKED` (an in-flight
COMPLETE wins the race: the locked row is skipped, then the guarded UPDATE no longer matches). For dead
workers' tasks plain `FOR UPDATE` is used, and the row is re-checked after the lock. `on_leadership_acquired`
applies the restart grace.

### 9.4 `handlers/cpu.py`
`prime_count`: segmented sieve (256 Ki-number segments, bytearray slice assignment), verified against a naive
implementation and π(10⁶) = 78 498. `matrix_multiply`: seeded integers, row-by-row product with a streaming
SHA-256. `image_process`: deterministic synthetic image + whitelisted Pillow filters, JPEG thumbnail.
`sha256_chain`: iterated hashing.

## 10. Expected questions and answers

**Q: How do you detect a crashed worker?** Missing heartbeats: SUSPECT after 6 s and DEAD after 10 s. Its tasks are
recovered immediately. Independently, every task lease (15 s) must be renewed; an expired lease is recovered
even if the worker still heartbeats.

**Q: What if the worker was only slow (false suspicion)?** Its task is re-executed elsewhere. When it wakes up, its
RENEW/COMPLETE carry the old fencing token and get 409; its heartbeat gets 410, so it re-registers as a new
incarnation. Scenario G and `test_frozen_worker_cannot_overwrite_the_committed_result` show this.

**Q: How do you enforce timeouts?** The worker runs CPU tasks in a child process and SIGKILLs it at
`timeout_seconds` (`TaskTimeout` → FAIL TIMEOUT, retryable). As a backup the broker refuses renewals after the
deadline and the recovery loop marks the attempt TIMED_OUT.

**Q: Why exponential backoff?** If a failure is caused by load, immediate retries make it worse. Exponential
delays (1, 2, 4 … s, capped at 30 s) give the system time to recover, and jitter prevents synchronised retry storms.

**Q: Can a task be retried forever?** No. Every assignment increments `attempt_count`; the CHECK
`attempt_count <= max_attempts` and `retry_or_fail` move it to FAILED when attempts are exhausted. Scenario C
shows 3 attempts, then `RETRY_WAIT → FAILED`.

**Q: What happens to a running task when the autoscaler removes a worker?** Only idle workers are removed in
automatic mode. A drained worker stops claiming and finishes its tasks (up to 30 s); leftovers are released for
immediate retry. Experiment E measured 0 interrupted tasks.

**Q: Why processes instead of threads for CPU tasks?** The GIL prevents parallel CPU work in threads, and a
thread cannot be force-killed. A process gives parallelism, isolation, a memory limit and a reliable kill.
