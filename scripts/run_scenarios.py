"""Run demonstration scenarios from the terminal (backup for the dashboard's Demo page).

    python scripts/run_scenarios.py A B C          # against http://localhost:8000
    DTQ_API=http://host:8000 DTQ_ADMIN_TOKEN=... python scripts/run_scenarios.py G

Prints every step as the scenario progresses and exits non-zero if any scenario fails.
Requires only httpx (pip install httpx).
"""

import os
import sys
import time

import httpx

API = os.environ.get("DTQ_API", "http://localhost:8000")
ADMIN = {"X-Admin-Token": os.environ.get("DTQ_ADMIN_TOKEN", "dev-admin-token")}


def run(client: httpx.Client, key: str) -> bool:
    r = client.post(f"/api/v1/demo/scenarios/{key}/run", headers=ADMIN)
    if r.status_code != 202:
        print(f"could not start scenario {key}: {r.status_code} {r.text}")
        return False
    run_id, shown, started = r.json()["run_id"], 0, time.time()
    while True:
        try:
            data = client.get(f"/api/v1/demo/runs/{run_id}").json()
        except httpx.HTTPError:
            time.sleep(1)
            continue
        for step in data["steps"][shown:]:
            print(f"  {step['t']:6.1f}s  {step['message']}")
        shown = len(data["steps"])
        if data["status"] != "running":
            print(f"=== scenario {key}: {data['status'].upper()} in {time.time() - started:.0f}s {data['error'] or ''}\n")
            return data["status"] == "passed"
        time.sleep(1)


def main() -> int:
    keys = [k.upper() for k in sys.argv[1:]] or list("ABCDEFG")
    with httpx.Client(base_url=API, timeout=30) as client:
        results = [run(client, k) for k in keys]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
