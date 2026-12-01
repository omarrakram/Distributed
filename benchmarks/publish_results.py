"""Publish measured benchmark rows (from the CSVs) to a running stack so the dashboard's
Analytics page can display them, e.g. after a fresh deployment wiped the database.

    python benchmarks/publish_results.py [--api http://localhost:8000]

Only rows that were actually measured (experiment_*_runs.csv) are sent, marked "imported_from".
"""

from __future__ import annotations

import argparse
import csv
import os
from pathlib import Path

import httpx

RESULTS = Path(__file__).resolve().parent / "results"


def as_number(value: str):
    try:
        f = float(value)
        return int(f) if f.is_integer() and "." not in value else f
    except (TypeError, ValueError):
        return value


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default=os.environ.get("DTQ_API", "http://localhost:8000"))
    ap.add_argument("--admin-token", default=os.environ.get("DTQ_ADMIN_TOKEN", "dev-admin-token"))
    args = ap.parse_args()
    env = (RESULTS / "environment.json").read_text() if (RESULTS / "environment.json").exists() else "{}"
    sent = 0
    with httpx.Client(base_url=args.api, timeout=30, headers={"X-Admin-Token": args.admin_token}) as c:
        existing = {(r["experiment"], r["label"], r["trial"]) for r in c.get("/api/v1/benchmarks").json()}
        for path in sorted(RESULTS.glob("experiment_*_runs.csv")):
            for row in csv.DictReader(open(path)):
                metrics = {k: as_number(v) for k, v in row.items()}
                exp = row["experiment"]
                if exp == "A":
                    label = f"{row['workload']} {row['workers']} worker(s)"
                    config = {"workload": row["workload"], "workers": int(row["workers"])}
                elif exp in ("D", "D2"):
                    label = f"{row['mode']} capacity (trial {row['trial']})"
                    config = {"mode": row["mode"]}
                elif exp == "C":
                    label = f"{row['tasks']} tasks"
                    config = {"tasks": int(row["tasks"])}
                else:
                    label = f"kill busy worker (trial {row['trial']})"
                    config = {}
                key = (exp, label, int(row["trial"]))
                if key in existing:
                    continue
                body = {"experiment": exp, "label": label, "trial": int(row["trial"]),
                        "started_at": "1970-01-01T00:00:00+00:00", "status": "completed",
                        "config": config | {"imported_from": path.name}, "metrics": metrics,
                        "environment": {"source": "benchmarks/results/environment.json", "recorded": env[:2000]}}
                c.post("/api/v1/benchmarks", json=body).raise_for_status()
                sent += 1
    print(f"published {sent} measured benchmark rows to {args.api}")


if __name__ == "__main__":
    main()
