# Live demonstration script (≈ 12 minutes)

Storyline from proposal slide 18: **Submit → Distribute → Fail → Recover → Verify**, then the finale, **bounded scale-out**.
Every step below has a dashboard path and a command-line fallback.

## 0. Before the session (10 minutes earlier)

Start the stack:

```bash
docker compose up -d --build
```

Check that it is healthy; expect `"status":"healthy"` and three workers:

```bash
curl -s localhost:8000/api/v1/system/health
```

Then prepare the screen:

1. Open http://localhost:8080 (Overview).
2. Press **Unlock** and enter the admin token (`DTQ_ADMIN_TOKEN`, default `dev-admin-token`).
3. Optional, for a clean slate: Demo page → **Reset demo data**. This only deletes the `demo` namespace.
4. Keep a terminal open with `docker ps --filter label=dtq.managed=true` ready. It shows that workers are real containers.

## 1. Architecture tour — 1 min (Omar)

**Architecture** page: every box is a separate process. Click **Task broker** to show the queue counters and the
recovery leader. Point out PostgreSQL as the single source of truth, and that workers talk only to the broker.

## 2. Submit + distribute — 2 min (Reem)

Demo page → **Scenario A — Run**, or Tasks page → preset **12 × delay 3 s**.

**Expected:**
- 15 tasks complete in about 7 s.
- The run panel reports 3 distinct workers with up to 6 tasks running simultaneously (3 workers × 2 slots).
- Architecture page: animated links on every worker. Workers page: slot bars fill up.

**Say:** "The broker hands each task, in FIFO order, to the least-loaded waiting worker; a row lock with
`SKIP LOCKED` makes a double assignment impossible."

## 3. Fail → recover — 3 min (Malak)

Demo page → **Scenario B — Run**. For a manual version, submit `6 × delay 15 s`, then on the Workers page press
**Kill** on a busy worker.

**Expected timeline:**

| t | What happens |
|---|---|
| 0 s | SIGKILL |
| ≈ 6 s | worker badge turns **SUSPECT** (amber) |
| ≈ 10 s | **DEAD** (red); event `task.recovered`; the task goes back to `RETRY_WAIT` |
| ≈ 11 s | reassigned to another worker (attempt 2) |
| ≈ 25 s | COMPLETED |

Open the task (click its id): the attempt history shows attempt 1 `LOST (WORKER_DEAD)` and attempt 2 `SUCCEEDED`
on a different worker. The autoscaler replaces the dead container (event `scale.replace`).

**Terminal proof:**

```bash
docker ps -a --filter label=dtq.managed=true --format '{{.Names}} {{.Status}}'
```

## 4. Verify (exactly-once effect) — 2 min (Lama)

Demo page → **Scenario G — Run**. It freezes a busy worker longer than the dead timeout, lets another worker
commit the result, then wakes the frozen one.

**Expected steps:**
- The broker rejects the revived worker's late message (`stale_attempt`).
- Replaying the old attempt's COMPLETE returns **HTTP 409**.
- Replaying the committing attempt's COMPLETE returns **200 `duplicate`**.
- The committed result is unchanged.

Open the task: **Lifecycle transitions** come from a database trigger, and illegal transitions are rejected.

Also run **Scenario C**: a permanent failure gets 3 attempts with growing backoff (≈ 1 s, then 2 s), then `RETRY_WAIT → FAILED`.

## 5. Persistence — 1 min (Lama / Omar)

Demo page → **Scenario F**. The broker container is restarted mid-run; committed results are unchanged and the
in-flight work completes.

Optionally restart the API to show the dashboard reconnecting (top bar: *Reconnecting* → *Live*):

```bash
docker compose restart api
```

## 6. Dynamic scaling finale — 3 min (Habiba)

Demo page → **Scenario D**, then **Scenario E**. D submits 70 tasks.

**Expected:**
- Autoscaling page: *Scale-up pressure sustained* fills, and decisions `scale_up 3→4→5…` appear with reasons.
- New `dtq-worker-*` containers appear in `docker ps`.
- In E, after the queue drains, `scale_down` decisions remove idle workers back to 3, with 0 interrupted tasks.
- **Analytics** page: throughput per minute, latency, worker utilisation, recovery delays, and the measured
  scalability results from `benchmarks/`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| System badge *degraded*, workers 0 | Run `docker compose logs agent autoscaler --tail=50`. The agent needs `/var/run/docker.sock` (Docker Desktop: enable it in Settings → Advanced). |
| Buttons show "admin token required" | Press **Unlock** and enter `DTQ_ADMIN_TOKEN`. |
| "demo_mode_disabled" | Set `DTQ_DEMO_MODE=true` in `.env`, then `docker compose up -d`. |
| Port already in use | Change `DTQ_HTTP_PORT` / `DTQ_API_PORT` / `DTQ_BROKER_PORT` in `.env`. |
| Scenario stuck | Check the Logs page (severity ERROR). Scenarios time out and report FAILED with the reason. |
| Leftover worker containers after `down` | `scripts/stop.sh` (or `stop.ps1`) removes them. |

## Backup procedures

1. **No network or Docker Hub during the demo:** images are built beforehand. Run `docker compose up -d` without
   `--build`; it needs no internet access.
2. **Docker unavailable:** run the process-based stack with local PostgreSQL (see *Running without Docker* in
   `docs/REPORT.md` appendix). The agent then uses the process backend; kill and freeze still work through POSIX signals.
3. **Dashboard unusable:** run all scenarios from the terminal; each prints its live steps and verdict:

   ```bash
   python scripts/run_scenarios.py A B C
   ```

   Or with the test suite (prints PASS/FAIL per scenario):

   ```bash
   DTQ_E2E_API=http://localhost:8000 pytest backend/tests/e2e -v
   ```

4. **Everything fails:** show the recorded evidence: the test summary in `FINAL_DELIVERY.md` §3 (and the logs that
   `scripts/run_tests.sh` wrote to `docs/test-results/` on the demo machine), `benchmarks/results/RESULTS.md`
   (figures) and the screenshots in `docs/screenshots/`.
