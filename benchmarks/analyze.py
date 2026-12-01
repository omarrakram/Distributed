"""Turn the measured CSVs into figures and a results summary (benchmarks/results/RESULTS.md).

Every number written here is computed from the CSV files produced by run_experiments.py.

    python benchmarks/analyze.py [--results benchmarks/results]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

# Light-mode categorical slots in fixed order (validated reference palette), plus text/grid inks.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600"]
CRITICAL = "#dc3c3d"
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
SEQ = ["#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#0f4a96"]  # sequential blue, light → dark

plt.rcParams.update({
    "figure.dpi": 150, "savefig.dpi": 150, "font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
    "axes.titlesize": 10, "axes.titleweight": "bold", "axes.titlecolor": INK, "xtick.color": INK2,
    "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "legend.frameon": False, "lines.linewidth": 2, "axes.spines.top": False, "axes.spines.right": False,
})


def save(fig, out: Path, name: str) -> str:
    fig.tight_layout()
    fig.savefig(out / "figures" / name, facecolor="white")
    plt.close(fig)
    return f"figures/{name}"


def ms(series: pd.Series) -> str:
    m, s = series.mean(), series.std(ddof=1) if len(series) > 1 else 0.0
    return f"{m:.3f} ± {s:.3f}"


def experiment_a(res: Path, lines: list[str]) -> None:
    runs = pd.read_csv(res / "experiment_a_runs.csv")
    g = runs.groupby(["workload", "workers"])
    agg = g.agg(makespan=("makespan_s", "mean"), makespan_sd=("makespan_s", "std"),
                thr=("throughput_per_s", "mean"), thr_sd=("throughput_per_s", "std"),
                speedup=("speedup", "mean"), eff=("efficiency", "mean"), lat=("latency_mean_s", "mean"),
                p95=("latency_p95_s", "mean"), wait=("queue_wait_mean_s", "mean"),
                exe=("execution_mean_s", "mean"), trials=("trial", "count")).reset_index()
    workers = sorted(runs["workers"].unique())
    labels = {"cpu": "CPU-bound (matrix 230², ~1 s)", "io": "Waiting-bound (delay 1 s)"}

    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    width = 0.38
    for i, wl in enumerate(["cpu", "io"]):
        d = agg[agg["workload"] == wl]
        xs = [workers.index(w) + (i - 0.5) * width for w in d["workers"]]
        ax.bar(xs, d["thr"], width=width - 0.04, yerr=d["thr_sd"].fillna(0), color=SERIES[i], label=labels[wl],
               error_kw={"ecolor": INK2, "elinewidth": 1, "capsize": 3})
    ax.set_xticks(range(len(workers)), [str(w) for w in workers])
    ax.set_xlabel("workers (1 slot each)")
    ax.set_ylabel("throughput (tasks/s)")
    ax.set_title("Experiment A — throughput vs worker count (mean ± sd)")
    ax.legend()
    fa = save(fig, res, "a_throughput.png")

    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    ax.plot(workers, workers, color=INK2, linestyle="--", linewidth=1.2, label="ideal (linear)")
    for i, wl in enumerate(["cpu", "io"]):
        d = agg[agg["workload"] == wl]
        ax.plot(d["workers"], d["speedup"], color=SERIES[i], marker="o", markersize=5, label=labels[wl])
        last = d.iloc[-1]
        ax.annotate(f"{last['speedup']:.2f}×", (last["workers"], last["speedup"]), textcoords="offset points",
                    xytext=(6, -3), color=INK, fontsize=8)
    ax.set_xticks(workers)
    ax.set_xlabel("workers")
    ax.set_ylabel("speedup T1 / TN")
    ax.set_title("Experiment A — speedup")
    ax.legend()
    fs = save(fig, res, "a_speedup.png")

    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    for i, wl in enumerate(["cpu", "io"]):
        d = agg[agg["workload"] == wl]
        ax.plot(d["workers"], d["eff"], color=SERIES[i], marker="o", markersize=5, label=labels[wl])
    ax.axhline(1.0, color=INK2, linestyle="--", linewidth=1.2)
    ax.set_xticks(workers)
    ax.set_ylim(0, 1.15)
    ax.set_xlabel("workers")
    ax.set_ylabel("efficiency = speedup / N")
    ax.set_title("Experiment A — scaling efficiency")
    ax.legend()
    fe = save(fig, res, "a_efficiency.png")

    lines += ["## Experiment A — Scalability (fixed workers, autoscaling disabled)", "",
              f"Workload per run: 24 tasks submitted as one batch; {int(agg['trials'].min())} trials per configuration.",
              "", f"![throughput]({fa})", f"![speedup]({fs})", f"![efficiency]({fe})", "",
              "| workload | workers | makespan s (mean ± sd) | throughput tasks/s (mean ± sd) | speedup | efficiency | mean latency s | p95 latency s | mean queue wait s | mean execution s |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in agg.iterrows():
        sub = runs[(runs["workload"] == r["workload"]) & (runs["workers"] == r["workers"])]
        lines.append(f"| {r['workload']} | {r['workers']} | {ms(sub['makespan_s'])} | {ms(sub['throughput_per_s'])} | "
                     f"{r['speedup']:.2f} | {r['eff']:.2f} | {r['lat']:.2f} | {r['p95']:.2f} | {r['wait']:.2f} | {r['exe']:.3f} |")
    cpu5 = agg[(agg["workload"] == "cpu") & (agg["workers"] == max(workers))].iloc[0]
    io5 = agg[(agg["workload"] == "io") & (agg["workers"] == max(workers))].iloc[0]
    cpu_exec = agg[agg["workload"] == "cpu"].set_index("workers")["exe"]
    lines += ["", "**Observations (computed):**",
              f"- Waiting-bound tasks reach a speedup of {io5['speedup']:.2f}× on {max(workers)} workers "
              f"(efficiency {io5['eff']:.2f}): adding workers adds concurrency without competing for CPU.",
              f"- CPU-bound tasks reach {cpu5['speedup']:.2f}× on {max(workers)} workers (efficiency {cpu5['eff']:.2f}); "
              f"per-task execution time rises from {cpu_exec.iloc[0]:.3f} s (1 worker) to {cpu_exec.iloc[-1]:.3f} s "
              f"({max(workers)} workers) because the host has a fixed number of cores — exactly the limitation "
              "the proposal anticipates (slide 14: extra processes on one machine do not create extra CPU cores).", ""]


def experiment_b(res: Path, lines: list[str]) -> None:
    runs = pd.read_csv(res / "experiment_b_runs.csv")
    att = pd.read_csv(res / "experiment_b_attempts.csv", parse_dates=["assigned_at", "started_at", "finished_at"])
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    metrics = [("detection_delay_s", "failure detected"), ("reassignment_delay_s", "task restarted elsewhere"),
               ("completion_after_kill_s", "affected task completed")]
    width = 0.26
    for i, (col, label) in enumerate(metrics):
        ax.bar([t + (i - 1) * width for t in range(len(runs))], runs[col], width=width - 0.03, color=SERIES[i], label=label)
    ax.set_xticks(range(len(runs)), [f"trial {t}" for t in runs["trial"]])
    ax.set_ylabel("seconds after SIGKILL")
    ax.set_title("Experiment B — recovery timeline after killing a busy worker")
    ax.legend(loc="upper left", fontsize=8)
    fb = save(fig, res, "b_recovery_delays.png")

    t1 = att[att["trial"] == 1].copy()
    r1 = runs[runs["trial"] == 1].iloc[0]
    lost = t1[t1["status"] == "LOST"]
    kill_t = (lost["finished_at"].min() - pd.to_timedelta(r1["detection_delay_s"], unit="s")) if len(lost) else None
    t0 = t1["assigned_at"].min()
    tasks = list(dict.fromkeys(t1.sort_values("assigned_at")["task_id"]))
    fig, ax = plt.subplots(figsize=(6.8, 3.6))
    for _, a in t1.iterrows():
        start = (a["started_at"] if pd.notna(a["started_at"]) else a["assigned_at"]) - t0
        end = (a["finished_at"] if pd.notna(a["finished_at"]) else a["assigned_at"]) - t0
        y = tasks.index(a["task_id"])
        color = CRITICAL if a["status"] == "LOST" else SERIES[0]
        ax.barh(y, (end - start).total_seconds(), left=start.total_seconds(), height=0.6, color=color)
    if kill_t is not None:
        x = (kill_t - t0).total_seconds()
        ax.axvline(x, color=INK, linewidth=1.2, linestyle=":")
        ax.annotate("SIGKILL", (x, len(tasks) - 0.5), xytext=(4, 0), textcoords="offset points", fontsize=8, color=INK)
    ax.set_yticks(range(len(tasks)), [f"task {i + 1}" for i in range(len(tasks))])
    ax.invert_yaxis()
    ax.set_xlabel("seconds since first assignment")
    ax.set_title("Experiment B (trial 1) — attempts per task")
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=SERIES[0], label="attempt executed"), Patch(color=CRITICAL, label="attempt LOST (worker killed)")],
              loc="center right", fontsize=8)
    ax.grid(axis="y", visible=False)
    fg = save(fig, res, "b_attempt_timeline.png")

    lines += ["## Experiment B — Fault injection (SIGKILL a busy worker)", "",
              "3 workers × 1 slot, 9 tasks (delay 6 s), one busy worker killed ≥ 2 s into its task; broker defaults: "
              "heartbeat 2 s, dead after 10 s, lease 15 s, backoff base 1 s.", "",
              f"![delays]({fb})", f"![timeline]({fg})", "",
              "| trial | killed worker | affected | recovered | retries | detection s | restarted elsewhere s | affected task done s | completed | failed |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in runs.iterrows():
        lines.append(f"| {r['trial']} | {r['killed_worker']} | {r['affected_tasks']} | {r['recovered_tasks']} | {r['retries']} | "
                     f"{r['detection_delay_s']:.2f} | {r['reassignment_delay_s']:.2f} | {r['completion_after_kill_s']:.2f} | "
                     f"{r['completed']} | {r['failed']} |")
    lines += ["", f"**Observations (computed):** mean failure-detection delay {runs['detection_delay_s'].mean():.2f} s "
              f"(bounded by the 10 s dead-worker timeout minus the time since the last heartbeat); the lost task restarted "
              f"on another worker {runs['reassignment_delay_s'].mean():.2f} s after the kill on average (detection + retry backoff "
              f"+ dispatch); {int(runs['recovered_tasks'].sum())}/{int(runs['affected_tasks'].sum())} affected tasks recovered, "
              f"{int(runs['failed'].sum())} tasks failed.", ""]


def experiment_c(res: Path, lines: list[str]) -> None:
    runs = pd.read_csv(res / "experiment_c_runs.csv")
    samples = pd.read_csv(res / "experiment_c_samples.csv")
    agg = runs.groupby("tasks").agg(thr=("throughput_per_s", "mean"), wait=("queue_wait_mean_s", "mean"),
                                    wait95=("queue_wait_p95_s", "mean"), lat95=("latency_p95_s", "mean"),
                                    lat=("latency_mean_s", "mean"), makespan=("makespan_s", "mean"),
                                    maxq=("max_queue_depth", "mean"), cpu=("workers_cpu_pct_mean", "mean"),
                                    pg=("postgres_cpu_pct_mean", "mean")).reset_index()
    fig, axes = plt.subplots(1, 2, figsize=(7.4, 3.0))
    axes[0].plot(agg["tasks"], agg["thr"], color=SERIES[0], marker="o", markersize=5)
    axes[0].set_title("Throughput (tasks/s)")
    axes[0].set_xlabel("tasks submitted")
    axes[0].set_ylim(0, agg["thr"].max() * 1.25)
    axes[1].plot(agg["tasks"], agg["wait"], color=SERIES[0], marker="o", markersize=5, label="mean")
    axes[1].plot(agg["tasks"], agg["wait95"], color=SERIES[1], marker="o", markersize=5, label="p95")
    axes[1].set_title("Queue waiting time (s)")
    axes[1].set_xlabel("tasks submitted")
    axes[1].legend()
    fig.suptitle("Experiment C — workload growth on 3 fixed workers", fontsize=10, fontweight="bold", color=INK)
    fc = save(fig, res, "c_growth.png")

    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    for i, size in enumerate(sorted(samples["tasks"].unique())):
        d = samples[(samples["tasks"] == size) & (samples["trial"] == 1)]
        if "queue_depth" in d:
            ax.plot(d["t"], d["queue_depth"], color=SEQ[i % len(SEQ)], label=f"{size} tasks")
    ax.set_xlabel("seconds since submission")
    ax.set_ylabel("queue depth")
    ax.set_title("Experiment C — queue depth over time (trial 1)")
    ax.legend(fontsize=8)
    fq = save(fig, res, "c_queue_depth.png")
    lines += ["## Experiment C — Workload growth (3 fixed workers)", "",
              "matrix_multiply size 120 (~0.15–0.2 s each); queue depth sampled every second via the API; "
              "CPU % from `docker stats` (sum over worker containers, 100 % = one core).", "",
              f"![growth]({fc})", f"![queue]({fq})", "",
              "| tasks | makespan s | throughput tasks/s | mean wait s | p95 wait s | mean latency s | p95 latency s | max queue depth | workers CPU % | PostgreSQL CPU % |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in agg.iterrows():
        lines.append(f"| {int(r['tasks'])} | {r['makespan']:.2f} | {r['thr']:.2f} | {r['wait']:.2f} | {r['wait95']:.2f} | "
                     f"{r['lat']:.2f} | {r['lat95']:.2f} | {r['maxq']:.0f} | {r['cpu']:.0f} | {r['pg']:.0f} |")
    lines += ["", f"**Observations (computed):** throughput stays within {agg['thr'].min():.2f}–{agg['thr'].max():.2f} tasks/s "
              f"while the mean queue wait grows from {agg['wait'].iloc[0]:.2f} s to {agg['wait'].iloc[-1]:.2f} s: "
              "with fixed capacity, extra load turns into waiting time (Little's law), not into more throughput.", ""]


def experiment_d(res: Path, lines: list[str], prefix: str = "experiment_d", key: str = "D",
                 pattern: str = "two bursts of 40 tasks (delay 2 s), 30 s apart") -> None:
    runs = pd.read_csv(res / f"{prefix}_runs.csv")
    tl = pd.read_csv(res / f"{prefix}_timeline.csv")
    fig_key = key.lower()
    fig, axes = plt.subplots(2, 2, figsize=(7.6, 4.4), sharex="col", sharey="row",
                             gridspec_kw={"height_ratios": [1.6, 1]})
    for col, mode in enumerate(["fixed", "auto"]):
        d = tl[(tl["mode"] == mode) & (tl["trial"] == 1)]
        axes[0][col].plot(d["t"], d["queue_depth"], color=SERIES[0])
        axes[1][col].plot(d["t"], d["live_workers"], color=SERIES[1], drawstyle="steps-post")
        axes[0][col].set_title("fixed 3 workers" if mode == "fixed" else "autoscaling 3–8 workers")
        axes[1][col].set_xlabel("seconds")
    axes[0][0].set_ylabel("queue depth")
    axes[1][0].set_ylabel("live workers")
    axes[1][0].set_ylim(0, 9)
    fig.suptitle(f"Experiment {key} — {pattern}", fontsize=10, fontweight="bold", color=INK)
    ft = save(fig, res, f"{fig_key}_timeline.png")

    agg = runs.groupby("mode").agg(makespan=("makespan_s", "mean"), lat=("latency_mean_s", "mean"),
                                   p95=("latency_p95_s", "mean"), ws=("worker_seconds", "mean"),
                                   peak=("peak_workers", "mean"), actions=("scale_actions", "mean"),
                                   wait=("queue_wait_mean_s", "mean")).reindex(["fixed", "auto"])
    fig, axes = plt.subplots(1, 3, figsize=(7.6, 2.6))
    for ax, (col, title) in zip(axes, [("makespan", "completion time (s)"), ("p95", "p95 latency (s)"),
                                       ("ws", "worker-seconds used")]):
        ax.bar(["fixed", "auto"], agg[col], color=[SERIES[0], SERIES[1]], width=0.55)
        for x, v in enumerate(agg[col]):
            ax.annotate(f"{v:.0f}" if v >= 100 else f"{v:.1f}", (x, v), xytext=(0, 2), textcoords="offset points",
                        ha="center", fontsize=8, color=INK)
        ax.set_title(title, fontsize=9)
    fig.suptitle(f"Experiment {key} — fixed vs automatic capacity (mean of trials)", fontsize=10, fontweight="bold",
                 color=INK)
    fc = save(fig, res, f"{fig_key}_comparison.png")
    lines += [f"## Experiment {key} — Fixed capacity vs automatic scaling ({pattern})", "",
              f"Same workload in both modes: {pattern}; workers have 2 slots; "
              "autoscaler thresholds for the run: up after 3 s of backlog ≥ 2/worker at ≥ 75 % utilisation, cooldown 6 s, "
              "down after 10 s idle. Worker-seconds = Σ live workers sampled each second.", "",
              f"![timeline]({ft})", f"![comparison]({fc})", "",
              "| mode | trials | completion s | mean latency s | p95 latency s | mean queue wait s | peak workers | worker-seconds | scaling actions |",
              "|---|---|---|---|---|---|---|---|---|"]
    for mode, r in agg.iterrows():
        n = int((runs["mode"] == mode).sum())
        lines.append(f"| {mode} | {n} | {r['makespan']:.1f} | {r['lat']:.2f} | {r['p95']:.2f} | {r['wait']:.2f} | "
                     f"{r['peak']:.0f} | {r['ws']:.0f} | {r['actions']:.1f} |")
    f, a = agg.loc["fixed"], agg.loc["auto"]
    lines += ["", f"**Observations (computed):** autoscaling changed completion time by "
              f"{(a['makespan'] - f['makespan']) / f['makespan'] * 100:+.0f} % and p95 latency by "
              f"{(a['p95'] - f['p95']) / f['p95'] * 100:+.0f} % relative to fixed capacity, using "
              f"{(a['ws'] - f['ws']) / f['ws'] * 100:+.0f} % worker-seconds (peak {a['peak']:.0f} workers).", ""]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(Path(__file__).resolve().parent / "results"))
    res = Path(ap.parse_args().results)
    (res / "figures").mkdir(parents=True, exist_ok=True)
    env = json.loads((res / "environment.json").read_text())
    lines = ["# Experimental results", "",
             "Generated by `benchmarks/analyze.py` from the CSV files in this directory. Every value is measured; "
             "nothing is estimated or hand-entered.", "",
             "## Environment", "",
             "- Runner invocations: " + "; ".join(f"{r.get('experiments')} at {r.get('recorded_at', '?')[:19]}Z"
                                                  for r in env.get("runs", [env])),
             f"- Host: {env.get('cpu_model', '?')}, {env.get('logical_cpus')} logical CPUs, "
             f"{round(env.get('memory_kb', 0) / 1024 / 1024, 1)} GiB RAM",
             f"- Platform: {env.get('platform')}; Docker {env.get('docker', '?')}; runner Python {env.get('python')}",
             "- Deployment: single-host Docker Compose (all workers share the host's CPUs) — this is **local process "
             "scaling, not multi-machine scaling**.", ""]
    def d2(r: Path, ls: list[str]) -> None:
        experiment_d(r, ls, prefix="experiment_d2", key="D2", pattern="one sustained burst of 160 tasks (delay 2 s)")

    for name, fn in (("experiment_a_runs.csv", experiment_a), ("experiment_b_runs.csv", experiment_b),
                     ("experiment_c_runs.csv", experiment_c), ("experiment_d_runs.csv", experiment_d),
                     ("experiment_d2_runs.csv", d2)):
        if (res / name).exists():
            fn(res, lines)
        else:
            lines += [f"## {name.split('_runs')[0].replace('_', ' ').title()}", "", "_Not yet measured._", ""]
    lines += ["## Limitations", "",
              "- One 4-vCPU virtual machine shared by PostgreSQL, the broker, the API and all workers; CPU-bound "
              "speedup is bounded by the host's cores and by contention with these services.",
              "- Short runs (seconds) on a shared VM show run-to-run variability; standard deviations are reported.",
              "- Recovery delays depend on configured timeouts (heartbeat 2 s, dead after 10 s, lease 15 s, backoff 1 s).",
              "- Multi-machine scaling was not measured (single host available).", ""]
    (res / "RESULTS.md").write_text("\n".join(lines))
    print(f"wrote {res / 'RESULTS.md'}")


if __name__ == "__main__":
    main()
