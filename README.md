# Distributed Task Queue — Fault Tolerance + Dynamic Worker Scaling

A working distributed task-processing platform built for the university Distributed Systems course.
It has a **custom task broker** (no RabbitMQ or Celery), **independent worker processes**, PostgreSQL as the
single source of truth, **heartbeat and lease-based failure detection with automatic recovery**, **fencing tokens**
against stale workers, **idempotent submission**, an **autoscaler that starts and stops real worker
containers**, and a live **React control-centre dashboard**.

> Team: Omar Akram · Reem Abobakr · Malak Mohamed · Lama Hassan Ataturk · Habiba Ahmed Mahmoud

```mermaid
flowchart LR
    UI[Dashboard :8080] --> API[API :8000]
    API --> DB[(PostgreSQL)]
    BROKER[Custom broker :8001] <--> DB
    W1[worker] & W2[worker] & W3[worker …] <-->|claim / heartbeat / renew / complete| BROKER
    AS[Autoscaler] --> DB
    AS --> AGENT[Worker agent]
    AGENT -. starts / stops / kills .-> W1 & W2 & W3
```

## Quick start

Requirements: Docker Desktop (Windows/macOS) or Docker Engine 24+ with Compose v2 (Linux). Nothing else is needed.

```bash
cp .env.example .env
```

```bash
docker compose up --build
```

Open the dashboard at **http://localhost:8080**. Interactive API docs are at **http://localhost:8000/docs**.
The system starts 3 worker containers automatically and autoscales between 3 and 8.
Admin controls (fault injection, scaling, demo scenarios) need the token from `DTQ_ADMIN_TOKEN`
(default `dev-admin-token`; **change it** in `.env` for any shared deployment).

Helper scripts wait until the system is healthy: `scripts/start.sh` / `scripts/stop.sh`, or the
PowerShell versions `scripts/start.ps1` / `scripts/stop.ps1` on Windows.

Submit work from the command line:

```bash
curl -X POST localhost:8000/api/v1/tasks/batch -H 'Content-Type: application/json' -d '{"template":{"type":"delay","payload":{"seconds":3}},"count":12}'
```

## What it demonstrates

| Concept (proposal slide 10) | Where it lives | How it is shown |
|---|---|---|
| Concurrency | independent worker processes, CPU tasks in child processes | Scenario A, Experiment A |
| Message passing | HTTP/JSON broker protocol: REGISTER, HEARTBEAT, CLAIM, START, RENEW, COMPLETE, FAIL, DRAIN, DEREGISTER | `docs/API_CONTRACTS.md` |
| Load balancing | FIFO tasks → least-utilised, round-robin worker (`dtq/broker/scheduler.py`) | Architecture page, Scenario A |
| Coordination | `FOR UPDATE SKIP LOCKED`, leases, fencing tokens, advisory-lock leader election | concurrency + stale-result tests |
| Persistence | PostgreSQL with constraint- and trigger-enforced state machine | Scenario F, restart tests |
| Fault tolerance | heartbeats → SUSPECT → DEAD, lease expiry, retries with backoff, bounded attempts | Scenarios B, C, G; Experiment B |
| Dynamic scaling | measure → decide → act → wait controller with real containers | Scenarios D, E; Experiment D |

Task lifecycle (slide 7), enforced by the database:
`PENDING → ASSIGNED → RUNNING → COMPLETED`, plus recovery `ASSIGNED/RUNNING → RETRY_WAIT → ASSIGNED` and
terminal `RETRY_WAIT → FAILED`.

There are seven task types: `prime_count`, `matrix_multiply`, `image_process`, `sha256`, `delay`,
`fail_transient` and `fail_permanent`. All are validated against typed specifications with hard limits; arbitrary
code is never executed.

**Delivery semantics.** Task execution is *at-least-once*, bounded by `max_attempts`. Each task has *exactly one
visible result*, enforced by a fenced, transactional commit. Submission is *idempotent* with an `Idempotency-Key`.
The system does **not** claim exactly-once execution.

## Repository layout

| Path | Contents |
|---|---|
| `backend/dtq/common` | configuration, logging, the shared protocol and task specifications |
| `backend/dtq/db`, `backend/migrations` | schema, migrations, the lifecycle state machine and repositories |
| `backend/dtq/broker` | the custom broker: scheduler, protocol routes, leadership, recovery, retry policy |
| `backend/dtq/worker` | worker runtime, executor and the seven task handlers |
| `backend/dtq/agent`, `backend/dtq/autoscaler` | worker-management agent and autoscaling controller |
| `backend/dtq/api` | public REST API, WebSocket feed and demo scenarios A–G |
| `backend/tests` | unit, integration, system (multi-process) and e2e tests |
| `frontend/` | React + TypeScript + Tailwind dashboard, with Vitest and Playwright tests |
| `benchmarks/` | experiment runner, analysis, and measured CSVs and figures |
| `docs/` | design documents, report, guides, demo script, audit |

## Running the tests

```bash
python3.12 -m venv .venv && . .venv/bin/activate && pip install -r backend/requirements-dev.txt
```

```bash
cd frontend && npm ci && cd ..
```

```bash
DTQ_TEST_ADMIN_DSN=postgresql://postgres:postgres@localhost:5432/postgres scripts/run_tests.sh
```

Add `--e2e` to also run the demo scenarios and Playwright against a running stack. The DSN must be a role that
can create databases; each test session uses a throw-away database. The script writes logs to `docs/test-results/` (not
version-controlled); the latest verified results are summarised in `FINAL_DELIVERY.md` §3.

## Documentation

- Requirements, architecture and design: `docs/REQUIREMENTS.md`, `docs/ARCHITECTURE.md`, `docs/TECHNICAL_DESIGN.md`, `docs/DATABASE_DESIGN.md`, `docs/API_CONTRACTS.md`
- Final report: `docs/REPORT.md`. Results: `benchmarks/results/RESULTS.md`
- Demo script: `docs/DEMO_SCRIPT.md`. Presentation outline: `docs/PRESENTATION.md`
- Multi-machine deployment: `docs/MULTI_MACHINE.md`
- Study guides and viva preparation: `docs/study-guides/`, `docs/VIVA_QA.md`
- Traceability matrix and audit: `docs/TRACEABILITY_MATRIX.md`, `docs/AUDIT_REPORT.md`
- Delivery summary: `FINAL_DELIVERY.md`
