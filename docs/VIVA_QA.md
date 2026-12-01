# Viva questions and answers (whole team)

Component-specific questions are at the end of each member's study guide (`docs/study-guides/0*_*.md`). These are
the system-level questions any member may be asked. Answer in your own words and point to the code or the evidence.

## Architecture

**1. Walk us through what happens when I submit a task.** API validates against the typed spec → INSERT as
`PENDING` (+ NOTIFY) → 201 after commit → a worker long-polls CLAIM → the broker's dispatch transaction assigns it
with `SKIP LOCKED` (attempt 1, fencing token 1, 10 s ack lease) → worker START (RUNNING, 15 s lease, renewed every
5 s) → COMPLETE commits the result with a guarded UPDATE → events stream to the dashboard.

**2. Which parts are "distributed"?** Seven kinds of independent processes (API, broker, agent, autoscaler, workers,
PostgreSQL, nginx) that communicate only over the network. Workers can run on other machines and need only the
broker URL and a token.

**3. Why is the broker "custom" if PostgreSQL stores the queue?** PostgreSQL provides durable, atomic storage. All
queueing *behaviour* is our code: FIFO ordering, capacity-aware fair assignment, leases, acknowledgements, fencing,
failure detection, retries with backoff, restart grace and leader election.

**4. What are the single points of failure?** PostgreSQL. Everything else restarts without data loss (demonstrated
for broker and API, and after an unplanned restart of the whole environment during development).

## Correctness

**5. Can a task be executed twice?** Yes — at-least-once. For example, a worker finishes a task but crashes before
COMPLETE, or a slow worker is declared dead. Attempts are bounded by `max_attempts`.

**6. Can a task have two results?** No. Only the attempt holding the current fencing token can move `RUNNING →
COMPLETED`; constraints allow a result only on `COMPLETED`; duplicate acks are no-ops; stale ones get 409.

**7. What exactly is a fencing token here?** `tasks.attempt_count`, incremented at every assignment and sent with
every message. A stale worker's token no longer matches, so its UPDATE affects zero rows.

**8. How do you know your claim logic is race-free?** Argument: row locks + `SKIP LOCKED` + guarded UPDATE +
trigger + unique attempt number. Evidence: `test_concurrent_dispatchers_never_double_assign` (20 concurrent
dispatchers, 200 tasks: 0 duplicates).

**9. How is time handled across machines?** Every lease and heartbeat comparison uses PostgreSQL's `now()`. Worker
clocks are never compared, so clock skew does not matter.

## Fault tolerance

**10. How long does recovery take after a crash?** Detection ≈ the 10 s dead timeout (measured 9.3–9.9 s), plus
1 s backoff, plus waiting for a free slot (measured restart 13.9–14.6 s after the kill with all workers busy).
Shorter timeouts give faster recovery but more false suspicions.

**11. What if the network is slow rather than broken?** SUSPECT at 6 s (no new work, nothing revoked). If heartbeats
resume the suspicion is cleared; if not, DEAD at 10 s. A falsely-declared worker's later messages are rejected
(Scenario G, partition test).

**12. What if the broker crashes in the middle of assigning?** The dispatch transaction rolls back and nothing is
assigned. If it crashes after commit but before replying, the worker gets the assignment again on its next claim
(redelivery) or the ack timeout recovers it.

**13. What if a task never finishes?** The worker kills the child process at `timeout_seconds`; the broker refuses
renewals past the deadline and marks the attempt TIMED_OUT; then retry or FAILED.

## Scaling and evaluation

**14. How does the autoscaler decide?** Scale up by 1 if backlog ≥ 2 per worker and utilisation ≥ 75 %
for 6 s; scale down by 1 if there is no backlog, utilisation ≤ 25 % and an idle worker for 20 s; at most once per
15 s; always within [3, 8]. Crashed workers are replaced. Every decision is logged with its reason.

**15. Why are your CPU speedups below linear at 5 workers?** The 4 vCPUs are shared with PostgreSQL and the
broker. Measured per-task execution time grows from 0.85 s to 1.15 s. Waiting-bound tasks scale to 4.76×.

**16. Did autoscaling help?** For sustained load, yes: −40 % completion time for +2 % worker-seconds (D2). For short
bursts it barely helped (D), because the controller is deliberately slower than a short burst to avoid
oscillating.

**17. Are your numbers trustworthy?** Each comes from timestamps stored by the system, with repeated trials and the
standard deviation reported. Raw CSVs and the scripts are in `benchmarks/`; anyone can re-run them. The
limitations (one VM, short runs) are documented.

## Process

**18. How did you test failures?** Real processes and real signals: SIGKILL, SIGSTOP/SIGCONT, a TCP proxy that
drops connections to simulate partitions, SIGTERM for drain, broker SIGKILL + restart, API restart. In Docker:
`docker kill`, `docker pause`, container restart.

**19. What bugs did testing find?** `EXTRACT` returning numeric (autoscaler crash loop); a missing cast in scenario
E's SQL; an imprecise 409 reason; a batch-seed default; a React effect returning a Promise (dashboard crash in
Chromium). All are fixed, with tests.

**20. What would you do next?** Database HA and broker replication (Raft), TLS between components, proportional or
predictive autoscaling, multi-machine benchmarks.
