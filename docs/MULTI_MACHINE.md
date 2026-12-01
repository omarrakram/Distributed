# Multi-machine deployment

The default deployment runs every component on one Docker host. Because workers talk to the system **only** through
the broker's HTTP protocol, they can run on any machine that can reach the broker. Workers never need database
credentials.

## Topology

| Machine | Runs | Must be reachable on |
|---|---|---|
| A (control plane) | `docker compose up` (postgres, broker, api, agent, autoscaler, frontend, local workers) | TCP 8001 (broker) from worker hosts; 8080/8000 for users |
| B, C, … (worker hosts) | worker processes or containers, optionally their own agent | TCP 8003, only if the autoscaler on A should control them |

All lease and heartbeat arithmetic uses PostgreSQL's clock on machine A, so worker clocks do not need to be
synchronised.

## 1. Prepare machine A

Set strong secrets in `.env` before exposing ports, then start the stack:

```bash
docker compose up -d --build
```

Set `DTQ_CLUSTER_TOKEN` (workers to broker), `DTQ_AGENT_TOKEN` and `DTQ_ADMIN_TOKEN`. Allow inbound TCP 8001 from
the worker hosts in the firewall.

## 2. Add plain workers on machine B

Either run the backend image from machine A's registry or build it on machine B:

```bash
docker build -t dtq-backend:latest ./backend
```

```bash
docker run -d --name dtq-remote-worker-1 -e DTQ_BROKER_URL=http://MACHINE_A_IP:8001 -e DTQ_CLUSTER_TOKEN=YOUR_CLUSTER_TOKEN -e DTQ_WORKER_NAME=remote-b-1 -e DTQ_WORKER_CAPACITY=2 dtq-backend:latest python -m dtq worker
```

Or run it without Docker (Python 3.12):

```bash
pip install -r backend/requirements.txt
```

```bash
cd backend && DTQ_CLUSTER_TOKEN=YOUR_CLUSTER_TOKEN python -m dtq worker --broker-url http://MACHINE_A_IP:8001 --name remote-b-1 --capacity 2
```

The worker registers, appears on the dashboard's Workers and Architecture pages (as *unmanaged*), and starts
claiming tasks. "Gracefully stop" from the dashboard drains it through the protocol: the broker marks it
`DRAINING`, the worker sees this in its heartbeat response, finishes its tasks and exits.

## 3. Let the autoscaler manage machine B (optional)

Run an agent on machine B with the process backend:

```bash
cd backend && DTQ_AGENT_ID=host-b DTQ_AGENT_BACKEND=process DTQ_AGENT_TOKEN=YOUR_AGENT_TOKEN DTQ_CLUSTER_TOKEN=YOUR_CLUSTER_TOKEN DTQ_WORKER_BROKER_URL=http://MACHINE_A_IP:8001 DTQ_PORT=8003 python -m dtq agent
```

On machine A, add it to `.env`, then recreate the two services that use it:

```bash
docker compose up -d autoscaler api
```

The `.env` entry is `DTQ_AGENT_URLS=http://agent:8003,http://MACHINE_B_IP:8003`.
The autoscaler starts new workers on the agent with the most free capacity. Each agent enforces its own
`DTQ_AGENT_MAX_WORKERS` cap.

## Security notes

- Expose only the broker port (and agent ports, if used) to trusted networks. All `/v1` routes require the tokens.
- The agent can start processes on its host: treat `DTQ_AGENT_TOKEN` like an SSH key.
- PostgreSQL is bound to `127.0.0.1` on machine A by default and should stay private.

## Verification performed

A real second physical machine was **not** available in the development environment. Cross-host behaviour was
exercised in two ways:

- The system tests run workers as separate OS processes outside any container, connecting through TCP
  (`backend/tests/system`), including through a TCP proxy that simulates partitions.
- In the Docker deployment, workers on the container network reach the broker by DNS, exactly as remote workers
  would use the published port.

Throughput figures in `benchmarks/results` are therefore *local process scaling on one host*, not multi-machine
scaling.
