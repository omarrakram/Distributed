# Study guide — Omar Akram (2023/01749): Architecture and integration

## 1. Relevant source files

| File | What it is |
|---|---|
| `docker-compose.yml`, `backend/Dockerfile`, `.env.example`, `scripts/*` | single-host deployment, configuration, start/stop/test scripts |
| `backend/dtq/__main__.py` | CLI: `python -m dtq api / broker / worker / agent / autoscaler / migrate / healthcheck` |
| `backend/dtq/common/config.py` | validated settings for every component (`DTQ_*` env vars) |
| `backend/dtq/common/protocol.py` | shared broker ↔ worker message models (the protocol) |
| `backend/dtq/common/task_specs.py` | typed payload specs and limits for the 7 task types |
| `backend/dtq/common/http.py`, `logging.py`, `pg_listener.py` | error envelope + token auth + retry, structured logs, resilient LISTEN |
| `backend/dtq/api/app.py`, `deps.py`, `schemas.py` | API service factory, auth dependencies, request models |
| `backend/dtq/api/routes/tasks.py`, `workers.py`, `scaling.py`, `observability.py`, `demo.py` | public REST routes |
| `backend/dtq/api/metrics.py`, `websocket.py`, `demo.py` | overview metrics, WebSocket hub, scenarios A–G |
| `backend/tests/system/conftest.py`, `tests/system/test_e2e_flow.py`, `tests/integration/test_api*.py`, `tests/e2e/*` | integration and end-to-end tests |

## 2. Responsibilities

You own the **shape of the system**: which processes exist, how they talk, how they are configured and deployed,
and the public API (the producer side of slide 5: *Client → API: validate + ID*). You also own the end-to-end
tests and the demonstration runner, which check that the components work together.

## 3. Key implementation decisions (and why)

1. **Custom broker + PostgreSQL as the single authority** (proposal S8, approach B). The alternative — an
   in-memory broker — would need its own write-ahead log to survive crashes. PostgreSQL gives durable, atomic
   transactions, and the coordination algorithms stay our own code.
2. **Every component is a separate process** with an explicit network interface (HTTP/JSON). Workers never talk
   to the database: the broker is the single enforcement point for fencing, and DB credentials stay off worker hosts.
3. **One Docker image, many roles** (`python -m dtq <role>`): consistent dependencies; the agent creates worker
   containers from the same image.
4. **The API is stateless.** It can be restarted any time; idempotency keys make client retries safe.
5. **Configuration is validated at start-up** (e.g. `heartbeat < suspect < dead`), so a bad setting fails fast.
6. **Two-level control authorisation:** destructive operations need `DTQ_DEMO_MODE=true` *and* `X-Admin-Token`.
   Only the agent has the Docker socket.

## 4. Important algorithms

- **Idempotent submission** (`tasks_repo.submit`): `INSERT … ON CONFLICT (idempotency_key) DO NOTHING RETURNING id`.
  If nothing is returned, it reads the existing row and compares `request_hash` (SHA-256 of the canonical request):
  equal → replay (`200` + `Idempotent-Replayed: true`); different → `409`. The unique index decides the single
  winner even when requests race.
- **WebSocket fan-out** (`api/websocket.py`): `LISTEN dtq_events` sets a flag; a pump waits 250 ms to batch
  bursts, reads `system_events WHERE id > last_id`, and broadcasts. NOTIFY is only a hint — the table is the truth.
  Snapshots (metrics, workers, scaling) are computed once per interval and shared by all clients.
- **Demo scenarios** (`api/demo.py`): each scenario drives the real system, then verifies the outcome from
  database records (e.g. computes maximum concurrency from attempt intervals with a sweep line).

## 5. Communication with other components

| Peer | Interface | Direction |
|---|---|---|
| Dashboard | REST `/api/v1/*` + WebSocket `/ws` (via nginx) | browser → API |
| PostgreSQL | SQL (submit, queries, config, commands) | API → DB |
| Broker | `GET /health`, `GET /v1/stats` (+ COMPLETE replays in Scenario G) | API → broker |
| Agent | kill / pause / service restart (`X-Agent-Token`) | API → agent |
| Autoscaler | indirect: config rows and the `control_commands` table | API → DB → autoscaler |

## 6. Distributed-systems theory you must know

- **Client–server and layered architecture**; why separating the control plane (API, autoscaler) from the data
  plane (broker, workers) helps.
- **Idempotency** (draft-ietf-httpapi-idempotency-key-header): retries are safe when the server deduplicates.
- **Statelessness and horizontal scaling** of the API.
- **CAP intuition:** a single PostgreSQL gives consistency; availability depends on it (documented limitation).
- **Observability:** logs, metrics and events; a stream (WebSocket) + back-fill (REST `after_id`) avoids gaps.

## 7. Failure scenarios in your area

| Failure | Behaviour |
|---|---|
| API crashes mid-request | if before commit: client retries (same key → one task); if after commit: replay returns the task |
| WebSocket drops | dashboard reconnects with exponential backoff + jitter, back-fills events via REST |
| Agent unreachable | `/system/health` → degraded; kill/pause return 409 `not_managed`; autoscaler holds |
| Broker unreachable | `/system/health` → down; submissions still work (tasks wait in the queue) |
| Bad configuration | process refuses to start with a validation error |

## 8. Demonstration responsibilities

Open the session (architecture tour on the Architecture page), introduce the concept table, and close with
limitations and future work. Backup: `scripts/run_scenarios.py` and `pytest tests/e2e`.

## 9. Code walkthrough

### 9.1 `dtq/__main__.py`
`main()` parses `python -m dtq <component>`. Each `cmd_*` builds that component's settings
(`BrokerSettings()`, …), configures JSON logging and starts uvicorn (`_serve`) or an asyncio loop. Imports are
inside the functions, so the CLI loads only what a role needs. `cmd_worker` chooses the multiprocessing start
method *before* any thread exists, and installs SIGTERM/SIGINT handlers that trigger a graceful drain.
`cmd_healthcheck` is used by Docker health checks.

### 9.2 `dtq/common/config.py`
Pydantic-settings classes with the `DTQ_` prefix. `BrokerSettings._check_timing` enforces
`heartbeat < suspect < dead`. `renew_interval_s = lease/3`, so two renewals can be lost. `insecure_defaults()`
warns when development tokens are still in use.

### 9.3 `dtq/common/protocol.py`
The messages of the broker protocol. `extra="forbid"` rejects unknown fields. `FencedRequest` (worker_id,
attempt_id, fencing_token) is the base of every task-mutating message. `StaleReason` lists the 409 reasons.

### 9.4 `dtq/api/routes/tasks.py`
`_validate()` turns `UnknownTaskType`/`ValidationError` into structured `422`s (`details[].loc` points into the
payload). `submit_task` reads the key from the body or the `Idempotency-Key` header. `submit_batch` validates
every item, then inserts all of them in one statement (`unnest`) — all-or-nothing.

### 9.5 `dtq/api/routes/workers.py`
`drain` inserts a `control_commands` row (the autoscaler is the single owner of capacity, which avoids two
components stopping different workers at once). `kill`/`pause` locate the managing agent and call it
directly (fault injection must be immediate), recording `killed_at` from the database clock.

### 9.6 `dtq/api/websocket.py`
`Hub.start()` launches three tasks (listener, event pump, snapshot loop). `handle()` sends `hello` + an
immediate snapshot, then answers pings. Slow clients are dropped after a 5 s send timeout.

### 9.7 `docker-compose.yml`
`migrate` runs once (`service_completed_successfully`) before api/broker start. The agent alone mounts
`/var/run/docker.sock` and runs as root. Workers are not compose services: the agent creates them on network
`dtq-net`, so they resolve `broker` by DNS.

## 10. Expected questions and answers

**Q: Why not RabbitMQ?** The proposal's approach B: implementing scheduling, leases and recovery ourselves gives full
visibility into the core algorithms (slide 8). We still rely on PostgreSQL for durability and atomic transactions,
which the brief allows.

**Q: What is a single point of failure in your design?** PostgreSQL. If it is down, nothing progresses, but nothing
committed is lost. Broker, API, agent and autoscaler can all restart. Database HA (replication + failover) is future work.

**Q: How do clients avoid creating a task twice when they retry?** With the `Idempotency-Key` header. A unique index
means only one row can exist; a replay returns it with `Idempotent-Replayed: true`, and a different body with the
same key is rejected with 409.

**Q: Why HTTP and not raw sockets?** HTTP/JSON gives a debuggable, explicit message schema (OpenAPI), works through
firewalls and proxies, and still demonstrates message passing — each request is a message with a defined type.
Long-polling gives low-latency delivery without inbound connections to workers.

**Q: How does the dashboard stay live?** WebSocket frames for events and snapshots. On reconnect it fetches missed
events with `GET /events?after_id=…`, so no event is lost while disconnected.

**Q: How did you test integration?** System tests start broker, API, workers, agent and autoscaler as separate OS
processes (`tests/system`), and e2e tests run all demo scenarios against the Docker stack (`tests/e2e`).
Playwright drives the real dashboard.

**Q: How would you deploy on several machines?** Publish the broker port and run workers elsewhere with
`DTQ_BROKER_URL` and the cluster token; optionally an agent per host added to `DTQ_AGENT_URLS`
(`docs/MULTI_MACHINE.md`). Leases use the DB clock, so worker clocks do not matter.
