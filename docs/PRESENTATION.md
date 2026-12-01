# Final presentation — slide outline (≈ 15 slides + live demo)

Visual identity: the proposal deck's dark navy background, cyan accents, green = healthy, amber = warning,
red = failure. Dashboard screenshots are in `docs/screenshots/` and result figures in `benchmarks/results/figures/`.
Every number on a slide must come from `benchmarks/results/RESULTS.md` or the test logs.

| # | Slide | Content | Presenter |
|---|---|---|---|
| 1 | Title | *Distributed Task Queue — Fault Tolerance + Dynamic Worker Scaling*; team and IDs | Omar |
| 2 | Problem and motivation | Single executor = bottleneck and single point of failure (proposal S2); goal: faster, recoverable, observable | Omar |
| 3 | What we built | Custom broker (approach B), PostgreSQL authority, independent worker containers, agent + autoscaler, dashboard. One diagram (`docs/ARCHITECTURE.md` §3) | Omar |
| 4 | Distributed-systems concepts | Table: concurrency, message passing, load balancing, coordination, persistence, fault tolerance → code → test (README table) | Omar |
| 5 | The custom broker | Pull transport + central arbitration; FIFO + least-utilised round robin; dispatch transaction with `FOR UPDATE SKIP LOCKED`; test: 20 concurrent dispatchers, 200 tasks, 0 double assignments | Reem |
| 6 | Protocol and leases | REGISTER/HEARTBEAT/CLAIM/START/RENEW/COMPLETE/FAIL; leases on DB time; fencing token = attempt number (sequence diagram from `API_CONTRACTS.md`) | Reem |
| 7 | Task lifecycle | Slide 7 state machine, enforced by trigger + `task_state_transitions` table; 23 illegal transitions rejected (test); attempt history | Lama |
| 8 | Exactly one visible result | Guarded UPDATE with fencing pair; duplicate ack → `duplicate`; stale → 409; idempotency keys (unique index + request hash) | Lama |
| 9 | Workers and failure detection | Worker runtime (child processes for CPU tasks, timeouts), heartbeats → SUSPECT → DEAD, lease expiry, restart grace | Malak |
| 10 | Recovery | Retry with exponential backoff, bounded attempts, failure matrix (crash before/during/after execution, partition, timeout) | Malak |
| 11 | **Live demo** | `docs/DEMO_SCRIPT.md` steps 2–6 (Scenarios A, B, G, C, F, D/E) | All |
| 12 | Dynamic scaling | Measure → decide → act → wait; hysteresis, cooldown, hard caps; decisions with reasons (screenshot) | Habiba |
| 13 | Results: scalability | `a_throughput.png`, `a_speedup.png`: waiting-bound ≈ linear; CPU-bound flattens beyond the host's 4 cores | Habiba |
| 14 | Results: fault injection and scaling | `b_recovery_delays.png` (detection ≈ heartbeat timeout), `d_comparison.png` (fixed vs auto) | Habiba |
| 15 | Challenges and limitations | DB single point of failure; false suspicion → duplicate execution (safe by fencing); one host ≠ multi-machine; bugs found by tests (PG `EXTRACT` returns numeric, React effect returned a Promise) | Omar |
| 16 | Conclusion and future work | Broker replication (Raft), DB HA, priority classes, per-type routing, multi-host benchmarks | Omar |

## Talking points that examiners usually probe

- *"Is it exactly-once?"* No: at-least-once execution, bounded retries, exactly one committed result (slide 8).
- *"What if the broker dies?"* Nothing is lost: all state is in PostgreSQL. Workers retry, and the new leader extends leases (restart grace). This was shown with a real container restart in Scenario F.
- *"What if a slow worker is wrongly declared dead?"* The task runs twice, but the late result is rejected by the fencing token (Scenario G).
- *"Why not RabbitMQ?"* The proposal's approach B: the coordination mechanisms are the learning objective.
- *"Why does CPU speedup stop at about 3.5×?"* A 4-vCPU host shared with the database and broker (proposal slide 14).
