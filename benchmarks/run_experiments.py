"""Experimental evaluation runner (proposal slide 17 + brief §15).

Runs against a live stack (default: the Docker Compose deployment) using only the
public API. Every number written to CSV comes from task timestamps stored in
PostgreSQL by the system itself — nothing is simulated or estimated.

    python benchmarks/run_experiments.py --experiments A,B,C,D --trials 3

Experiments
  A  Scalability: 1/2/3/5 fixed workers (autoscaling disabled), CPU- vs waiting-bound workloads
  B  Fault injection: SIGKILL a busy worker during execution; detection/recovery delays
  C  Workload growth: 10..200 tasks on 3 fixed workers; queue wait, latency, throughput, resources
  D  Dynamic scaling: fixed 3 workers vs autoscaling 3..8 under the same bursty workload (2 × 40 tasks)
  D2 Same comparison under one sustained burst (160 tasks)
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import statistics
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent
WORKLOADS = {
    # ~1 s of pure-Python CPU work per task in a worker container on the reference host
    "cpu": {"type": "matrix_multiply", "payload": {"size": 230}, "vary_seed": True},
    # ~1 s of waiting, no CPU (I/O-like)
    "io": {"type": "delay", "payload": {"seconds": 1.0}, "vary_seed": False},
}
DEFAULT_SCALING = {"mode": "auto", "min_workers": 3, "max_workers": 8, "worker_capacity": 2,
                   "scale_up_backlog_per_worker": 2.0, "scale_up_utilization": 0.75, "scale_down_utilization": 0.25,
                   "scale_down_backlog": 0, "scale_up_sustain_seconds": 6, "scale_down_sustain_seconds": 20,
                   "cooldown_seconds": 15, "interval_seconds": 2.0, "scale_step": 1, "graceful_timeout_seconds": 30}


def ts(value: str | None) -> float | None:
    return datetime.fromisoformat(value).timestamp() if value else None


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    k = (len(values) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


class Runner:
    def __init__(self, api: str, token: str, out: Path) -> None:
        self.c = httpx.Client(base_url=api, timeout=60)
        self.h = {"X-Admin-Token": token}
        self.out = out
        out.mkdir(parents=True, exist_ok=True)
        (out / "figures").mkdir(exist_ok=True)

    # ------------------------------------------------------------------ control
    def log(self, msg: str) -> None:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)

    def put_config(self, **changes: Any) -> None:
        mode = changes.pop("mode", None)
        if changes:
            self.c.put("/api/v1/scaling/config", json=changes, headers=self.h).raise_for_status()
        if mode:
            self.c.post("/api/v1/scaling/mode", json={"mode": mode}, headers=self.h).raise_for_status()

    def workers(self) -> list[dict]:
        return self.c.get("/api/v1/workers").json()

    def wait_queue_empty(self, timeout: float = 600) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            m = self.c.get("/api/v1/metrics").json()
            if m["pending"] + m["assigned"] + m["running"] + m["retry_wait"] == 0:
                return
            time.sleep(1)
        raise RuntimeError("queue did not drain")

    def set_workers(self, n: int, capacity: int, timeout: float = 180) -> None:
        """Fixed worker count (manual mode). Replaces workers if their capacity differs."""
        live = [w for w in self.workers() if w["status"] in ("ACTIVE", "SUSPECT", "DRAINING")]
        if any(w["capacity"] != capacity for w in live):
            self.log(f"replacing workers to get capacity {capacity}")
            self.c.post("/api/v1/scaling/target", json={"target": 0}, headers=self.h).raise_for_status()
            self._wait_for(lambda ws: not [w for w in ws if w["status"] in ("ACTIVE", "SUSPECT", "DRAINING")], timeout)
        self.put_config(worker_capacity=capacity)
        self.c.post("/api/v1/scaling/target", json={"target": n}, headers=self.h).raise_for_status()

        def settled(ws: list[dict]) -> bool:
            active = [w for w in ws if w["status"] == "ACTIVE"]
            transient = [w for w in ws if w["status"] in ("SUSPECT", "DRAINING")]
            return len(active) == n and not transient and all(w["capacity"] == capacity for w in active)

        self._wait_for(settled, timeout)
        time.sleep(2)  # let fresh workers finish their first long-poll handshake
        self.log(f"{n} worker(s) of capacity {capacity} ready")

    def _wait_for(self, cond, timeout: float) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if cond(self.workers()):
                return
            time.sleep(1)
        raise RuntimeError("workers did not settle in time")

    # ------------------------------------------------------------------ batches
    def run_batch(self, workload: dict, count: int, timeout: float = 900) -> dict:
        self.wait_queue_empty()
        body = {"template": {"type": workload["type"], "payload": workload["payload"], "max_attempts": 3},
                "count": count, "vary_seed": workload["vary_seed"], "namespace": "bench"}
        started = datetime.now(timezone.utc)
        r = self.c.post("/api/v1/tasks/batch", json=body)
        r.raise_for_status()
        batch_id = r.json()["batch_id"]
        deadline = time.time() + timeout
        while time.time() < deadline:
            s = self.c.get(f"/api/v1/batches/{batch_id}").json()
            if s["done"]:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError(f"batch {batch_id} did not finish")
        detail = self.c.get(f"/api/v1/batches/{batch_id}", params={"include_tasks": True}).json()
        return {"batch_id": batch_id, "started": started, "tasks": detail["tasks"]}

    @staticmethod
    def metrics_of(tasks: list[dict]) -> dict:
        created = [ts(t["created_at"]) for t in tasks]
        done = [ts(t["completed_at"] or t["failed_at"]) for t in tasks]
        makespan = max(done) - min(created)
        lat = [t["latency_ms"] / 1000 for t in tasks if t["latency_ms"] is not None]
        wait = [t["queue_wait_ms"] / 1000 for t in tasks if t["queue_wait_ms"] is not None]
        exe = [t["execution_ms"] / 1000 for t in tasks if t["execution_ms"] is not None]
        completed = sum(1 for t in tasks if t["status"] == "COMPLETED")
        return {
            "tasks": len(tasks), "completed": completed, "failed": len(tasks) - completed,
            "makespan_s": round(makespan, 4), "throughput_per_s": round(completed / makespan, 4),
            "latency_mean_s": round(statistics.mean(lat), 4), "latency_p50_s": round(pct(lat, 0.5), 4),
            "latency_p95_s": round(pct(lat, 0.95), 4), "queue_wait_mean_s": round(statistics.mean(wait), 4),
            "queue_wait_p95_s": round(pct(wait, 0.95), 4), "execution_mean_s": round(statistics.mean(exe), 4) if exe else None,
            "attempts_total": sum(t["attempt_count"] for t in tasks),
            "distinct_workers": len({t["worker_name"] for t in tasks}),
        }

    def record(self, experiment: str, label: str, trial: int, started: datetime, config: dict, metrics: dict) -> None:
        body = {"experiment": experiment, "label": label, "trial": trial, "started_at": started.isoformat(),
                "finished_at": datetime.now(timezone.utc).isoformat(), "config": config, "metrics": metrics,
                "environment": {"host": platform.node()}}
        self.c.post("/api/v1/benchmarks", json=body, headers=self.h).raise_for_status()

    def write_csv(self, name: str, rows: list[dict]) -> None:
        if not rows:
            return
        keys: list[str] = []
        for row in rows:
            keys += [k for k in row if k not in keys]
        with open(self.out / name, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(rows)
        self.log(f"wrote {self.out / name} ({len(rows)} rows)")

    # -------------------------------------------------------------- experiments
    def experiment_a(self, trials: int, counts=(1, 2, 3, 5), tasks_per_run: int = 24) -> None:
        self.log("Experiment A: scalability with fixed worker counts (autoscaling disabled)")
        runs, raw = [], []
        for n in counts:
            self.set_workers(n, capacity=1)
            for trial in range(1, trials + 1):
                for wl_name, wl in WORKLOADS.items():
                    res = self.run_batch(wl, tasks_per_run)
                    m = self.metrics_of(res["tasks"])
                    row = {"experiment": "A", "workload": wl_name, "workers": n, "trial": trial, **m}
                    runs.append(row)
                    for t in res["tasks"]:
                        raw.append({"workload": wl_name, "workers": n, "trial": trial, **{
                            k: t[k] for k in ("id", "status", "attempt_count", "worker_name", "created_at",
                                              "first_assigned_at", "started_at", "completed_at", "queue_wait_ms",
                                              "execution_ms", "latency_ms")}})
                    self.log(f"A n={n} {wl_name} trial {trial}: makespan {m['makespan_s']:.2f}s "
                             f"throughput {m['throughput_per_s']:.3f}/s")
        # speedup / efficiency from mean makespans
        for wl_name in WORKLOADS:
            t1 = statistics.mean(r["makespan_s"] for r in runs if r["workload"] == wl_name and r["workers"] == 1)
            for r in runs:
                if r["workload"] == wl_name:
                    r["speedup"] = round(t1 / r["makespan_s"], 4)
                    r["efficiency"] = round(r["speedup"] / r["workers"], 4)
        for r in runs:
            self.record("A", f"{r['workload']} {r['workers']} worker(s)", r["trial"], datetime.now(timezone.utc),
                        {"workload": r["workload"], "workers": r["workers"], "tasks": tasks_per_run,
                         "task": WORKLOADS[r["workload"]]}, {k: v for k, v in r.items() if k not in ("experiment",)})
        self.write_csv("experiment_a_runs.csv", runs)
        self.write_csv("experiment_a_tasks.csv", raw)

    def experiment_b(self, trials: int) -> None:
        self.log("Experiment B: fault injection (SIGKILL of a busy worker)")
        rows, attempts_rows = [], []
        for trial in range(1, trials + 1):
            self.set_workers(3, capacity=1)
            self.wait_queue_empty()
            body = {"template": {"type": "delay", "payload": {"seconds": 6.0}, "max_attempts": 3}, "count": 9,
                    "namespace": "bench"}
            batch_id = self.c.post("/api/v1/tasks/batch", json=body).json()["batch_id"]
            victim = None
            deadline = time.time() + 60
            while victim is None and time.time() < deadline:
                for w in self.workers():
                    if w["status"] == "ACTIVE" and any(t["status"] == "RUNNING" for t in w["current_tasks"]):
                        started = [t for t in w["current_tasks"] if t["started_at"]]
                        if started and time.time() - ts(started[0]["started_at"]) > 2.0:
                            victim = w
                            break
                time.sleep(0.2)
            assert victim, "no busy worker found"
            kill = self.c.post(f"/api/v1/workers/{victim['id']}/kill", headers=self.h)
            kill.raise_for_status()
            killed_at = ts(kill.json()["killed_at"])
            self.log(f"B trial {trial}: killed {victim['name']}")
            while not self.c.get(f"/api/v1/batches/{batch_id}").json()["done"]:
                time.sleep(0.5)
            tasks = self.c.get(f"/api/v1/batches/{batch_id}", params={"include_tasks": True}).json()["tasks"]
            affected, detect, reassign, complete = 0, [], [], []
            for t in tasks:
                d = self.c.get(f"/api/v1/tasks/{t['id']}").json()
                for a in d["attempts"]:
                    attempts_rows.append({"trial": trial, "task_id": t["id"], "attempt_no": a["attempt_no"],
                                          "worker": a["worker_name"], "status": a["status"],
                                          "error_type": a["error_type"], "assigned_at": a["assigned_at"],
                                          "started_at": a["started_at"], "finished_at": a["finished_at"]})
                lost = [a for a in d["attempts"] if a["worker_id"] == victim["id"] and a["status"] == "LOST"]
                if lost:
                    affected += 1
                    nxt = d["attempts"][lost[0]["attempt_no"]] if len(d["attempts"]) > lost[0]["attempt_no"] else None
                    detect.append(ts(lost[0]["finished_at"]) - killed_at)
                    if nxt and nxt["started_at"]:
                        reassign.append(ts(nxt["started_at"]) - killed_at)
                    if d["completed_at"]:
                        complete.append(ts(d["completed_at"]) - killed_at)
            m = self.metrics_of(tasks)
            row = {"experiment": "B", "trial": trial, "killed_worker": victim["name"], "tasks": len(tasks),
                   "affected_tasks": affected, "recovered_tasks": len(complete),
                   "retries": m["attempts_total"] - len(tasks), "completed": m["completed"], "failed": m["failed"],
                   "detection_delay_s": round(statistics.mean(detect), 3) if detect else None,
                   "reassignment_delay_s": round(statistics.mean(reassign), 3) if reassign else None,
                   "completion_after_kill_s": round(max(complete), 3) if complete else None,
                   "makespan_s": m["makespan_s"]}
            rows.append(row)
            self.record("B", f"kill busy worker (trial {trial})", trial, datetime.now(timezone.utc),
                        {"workers": 3, "tasks": 9, "task": "delay 6s"}, row)
            self.log(f"B trial {trial}: affected {affected}, recovered {len(complete)}, "
                     f"detection {row['detection_delay_s']}s, reassignment {row['reassignment_delay_s']}s")
        self.write_csv("experiment_b_runs.csv", rows)
        self.write_csv("experiment_b_attempts.csv", attempts_rows)

    def experiment_c(self, trials: int, sizes=(10, 25, 50, 100, 200)) -> None:
        self.log("Experiment C: workload growth on 3 fixed workers")
        self.set_workers(3, capacity=1)
        wl = {"type": "matrix_multiply", "payload": {"size": 120}, "vary_seed": True}  # ~0.15-0.2 s each
        rows, samples = [], []
        for size in sizes:
            for trial in range(1, trials + 1):
                stop = threading.Event()
                sampler = threading.Thread(target=self._sample, args=(stop, samples, size, trial), daemon=True)
                sampler.start()
                res = self.run_batch(wl, size)
                stop.set()
                sampler.join()
                m = self.metrics_of(res["tasks"])
                mine = [s for s in samples if s["tasks"] == size and s["trial"] == trial]
                m["max_queue_depth"] = max((s["queue_depth"] for s in mine), default=None)
                cpu = [s["workers_cpu_pct"] for s in mine if s.get("workers_cpu_pct") is not None]
                m["workers_cpu_pct_mean"] = round(statistics.mean(cpu), 1) if cpu else None
                pg = [s["postgres_cpu_pct"] for s in mine if s.get("postgres_cpu_pct") is not None]
                m["postgres_cpu_pct_mean"] = round(statistics.mean(pg), 1) if pg else None
                row = {"experiment": "C", "tasks": size, "trial": trial, **m}
                rows.append(row)
                self.record("C", f"{size} tasks", trial, res["started"], {"workers": 3, "tasks": size, "task": wl}, row)
                self.log(f"C size={size} trial {trial}: throughput {m['throughput_per_s']:.2f}/s, "
                         f"wait p95 {m['queue_wait_p95_s']:.2f}s, max queue {m['max_queue_depth']}")
        self.write_csv("experiment_c_runs.csv", rows)
        self.write_csv("experiment_c_samples.csv", samples)

    def _sample(self, stop: threading.Event, out: list, size: int, trial: int) -> None:
        t0 = time.time()
        while not stop.is_set():
            row = {"tasks": size, "trial": trial, "t": round(time.time() - t0, 2)}
            try:
                m = self.c.get("/api/v1/metrics").json()
                row.update(queue_depth=m["queue_depth"], running=m["running"], busy_workers=m["workers"]["busy"])
            except httpx.HTTPError:
                pass
            row.update(docker_stats())
            out.append(row)
            stop.wait(1.0)

    def experiment_d(self, trials: int, bursts: int = 2, per_burst: int = 40, gap_s: float = 30.0,
                     key: str = "D", prefix: str = "experiment_d") -> None:
        """D: two short bursts (default). D2: one long sustained burst (bursts=1, per_burst=160)."""
        self.log(f"Experiment {key}: fixed capacity vs automatic scaling ({bursts} burst(s) × {per_burst} tasks)")
        rows, timeline = [], []
        auto_cfg = {"mode": "auto", "min_workers": 3, "max_workers": 8, "worker_capacity": 2,
                    "scale_up_sustain_seconds": 3, "cooldown_seconds": 6, "scale_down_sustain_seconds": 10,
                    "interval_seconds": 1.0, "scale_up_backlog_per_worker": 2.0, "scale_up_utilization": 0.75,
                    "scale_down_utilization": 0.25}
        for trial in range(1, trials + 1):
            for mode in ("fixed", "auto"):
                self.set_workers(3, capacity=2)
                if mode == "auto":
                    self.put_config(**auto_cfg)
                self.wait_queue_empty()
                t0 = time.time()
                started = datetime.now(timezone.utc)
                batches: list[str] = []
                stop = threading.Event()
                series: list[dict] = []

                def sample() -> None:
                    while not stop.is_set():
                        try:
                            ws = self.workers()
                            m = self.c.get("/api/v1/metrics").json()
                            series.append({"mode": mode, "trial": trial, "t": round(time.time() - t0, 2),
                                           "live_workers": sum(1 for w in ws if w["status"] in ("ACTIVE", "SUSPECT")),
                                           "queue_depth": m["queue_depth"], "running": m["running"]})
                        except httpx.HTTPError:
                            pass
                        stop.wait(1.0)

                th = threading.Thread(target=sample, daemon=True)
                th.start()
                for phase in range(bursts):  # bursts `gap_s` apart
                    if phase:
                        time.sleep(max(0.0, phase * gap_s - (time.time() - t0)))
                    r = self.c.post("/api/v1/tasks/batch", json={
                        "template": {"type": "delay", "payload": {"seconds": 2.0}}, "count": per_burst,
                        "namespace": "bench"})
                    batches.append(r.json()["batch_id"])
                    batch = r.json()["batch_id"]
                while not self.c.get(f"/api/v1/batches/{batch}").json()["done"] or \
                        self.c.get("/api/v1/metrics").json()["queue_depth"] > 0:
                    time.sleep(0.5)
                self.wait_queue_empty()
                stop.set()
                th.join()
                tasks = [t for b in batches for t in
                         self.c.get(f"/api/v1/batches/{b}", params={"include_tasks": True}).json()["tasks"]]
                m = self.metrics_of(tasks)
                worker_seconds = sum(s["live_workers"] for s in series)  # 1 s sampling interval
                row = {"experiment": key, "mode": mode, "trial": trial, "bursts": bursts, "per_burst": per_burst, **m,
                       "peak_workers": max(s["live_workers"] for s in series),
                       "worker_seconds": worker_seconds,
                       "scale_actions": sum(1 for d in self.c.get("/api/v1/scaling/decisions").json()
                                            if d["action"] in ("scale_up", "scale_down")
                                            and ts(d["ts"]) >= started.timestamp())}
                rows.append(row)
                timeline += series
                self.record(key, f"{mode} capacity (trial {trial})", trial, started,
                            {"mode": mode, "pattern": f"{bursts} burst(s) × {per_burst} × delay 2s, {gap_s:.0f} s apart"},
                            row)
                self.log(f"D {mode} trial {trial}: makespan {m['makespan_s']:.1f}s, latency mean "
                         f"{m['latency_mean_s']:.1f}s, peak {row['peak_workers']} workers, "
                         f"worker-seconds {worker_seconds}")
        self.write_csv(f"{prefix}_runs.csv", rows)
        self.write_csv(f"{prefix}_timeline.csv", timeline)

    def restore(self) -> None:
        self.wait_queue_empty()
        self.put_config(**DEFAULT_SCALING)
        self.log("restored default autoscaler configuration (auto, 3..8, capacity 2)")


def docker_stats() -> dict:
    try:
        out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{json .}}"], capture_output=True,
                             text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    workers = pg = 0.0
    seen = False
    for line in out.splitlines():
        try:
            s = json.loads(line)
        except ValueError:
            continue
        cpu = float(s["CPUPerc"].rstrip("%") or 0)
        if s["Name"].startswith("dtq-worker-"):
            workers += cpu
            seen = True
        elif s["Name"].startswith("dtq-postgres"):
            pg += cpu
    return {"workers_cpu_pct": round(workers, 1), "postgres_cpu_pct": round(pg, 1)} if seen else {}


def environment() -> dict:
    info: dict[str, Any] = {"recorded_at": datetime.now(timezone.utc).isoformat(), "platform": platform.platform(),
                            "python": platform.python_version(), "logical_cpus": os.cpu_count()}
    try:
        cpu = Path("/proc/cpuinfo").read_text()
        info["cpu_model"] = next(line.split(":", 1)[1].strip() for line in cpu.splitlines() if "model name" in line)
        mem = Path("/proc/meminfo").read_text().splitlines()[0]
        info["memory_kb"] = int(mem.split()[1])
    except (OSError, StopIteration):
        pass
    try:
        info["docker"] = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True,
                                        text=True, timeout=10).stdout.strip()
    except OSError:
        pass
    return info


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default=os.environ.get("DTQ_API", "http://localhost:8000"))
    ap.add_argument("--admin-token", default=os.environ.get("DTQ_ADMIN_TOKEN", "dev-admin-token"))
    ap.add_argument("--experiments", default="A,B,C,D")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--out", default=str(ROOT / "results"))
    args = ap.parse_args()
    r = Runner(args.api, args.admin_token, Path(args.out))
    env = environment()
    env["experiments"] = args.experiments
    env["trials"] = args.trials
    env["workloads"] = WORKLOADS
    env_file = Path(args.out) / "environment.json"
    history = json.loads(env_file.read_text()) if env_file.exists() else {}
    runs = history.get("runs", [dict(history)] if history else [])
    runs.append(env)
    env_file.write_text(json.dumps(env | {"runs": runs}, indent=2))  # latest at top level, every invocation kept
    try:
        for exp in args.experiments.upper().split(","):
            {"A": lambda: r.experiment_a(args.trials), "B": lambda: r.experiment_b(args.trials),
             "C": lambda: r.experiment_c(max(1, args.trials - 1)), "D": lambda: r.experiment_d(max(1, args.trials - 1)),
             "D2": lambda: r.experiment_d(max(1, args.trials - 1), bursts=1, per_burst=160, key="D2",
                                          prefix="experiment_d2"),
             }[exp.strip()]()
    finally:
        r.restore()


if __name__ == "__main__":
    main()
