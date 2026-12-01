"""End-to-end checks against a running Docker Compose stack (uses the docker-backed agent).

    docker compose up -d --build
    DTQ_E2E_API=http://localhost:8000 pytest tests/e2e -v
"""

from __future__ import annotations

import os
import time

import httpx
import pytest

API = os.environ.get("DTQ_E2E_API")
ADMIN = {"X-Admin-Token": os.environ.get("DTQ_E2E_ADMIN_TOKEN", "dev-admin-token")}
pytestmark = [pytest.mark.e2e, pytest.mark.skipif(not API, reason="set DTQ_E2E_API to run against a stack")]


@pytest.fixture(scope="module")
def client():
    with httpx.Client(base_url=API, timeout=30) as c:
        yield c


def test_stack_is_healthy_with_three_docker_workers(client):
    deadline = time.time() + 120
    while time.time() < deadline:
        health = client.get("/api/v1/system/health").json()
        if health["status"] == "healthy" and health["components"]["workers"]["ACTIVE"] >= 3:
            break
        time.sleep(2)
    assert health["status"] == "healthy"
    agents = health["components"]["agents"]
    assert agents and agents[0]["backend"] == "docker"


@pytest.mark.parametrize("key", ["A", "B", "C", "D", "E", "F", "G"])
def test_demo_scenario_passes(client, key):
    r = client.post(f"/api/v1/demo/scenarios/{key}/run", headers=ADMIN)
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]
    deadline = time.time() + 400
    while time.time() < deadline:
        try:
            run = client.get(f"/api/v1/demo/runs/{run_id}").json()
            if run["status"] != "running":
                break
        except httpx.HTTPError:  # scenario F restarts the broker; the API stays up
            pass
        time.sleep(1)
    assert run["status"] == "passed", f"{run['error']}\n" + "\n".join(s["message"] for s in run["steps"])
