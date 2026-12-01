"""Worker-management backends: real OS processes or real Docker containers.

The agent is the *only* component that can create, stop, kill or pause worker
processes. It only ever touches workers it created itself (tracked handles /
container labels), and it enforces a hard cap on how many it will run.
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from dtq.common.config import AgentSettings

log = logging.getLogger("dtq.agent")

BACKEND_ROOT = Path(__file__).resolve().parents[2]  # .../backend (so `python -m dtq` resolves)


@dataclass
class ManagedWorker:
    name: str
    handle: str                    # pid (process backend) or container id (docker backend)
    capacity: int
    started_at: float
    state: str = "starting"        # starting | running | paused | stopping | exited
    exit_code: int | None = None
    exited_at: float | None = None
    paused_until: float | None = None
    stop_requested_at: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d["uptime_s"] = round(time.time() - self.started_at, 1)
        return d


class BackendError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def new_worker_name() -> str:
    return f"worker-{secrets.token_hex(3)}"


class ProcessBackend:
    """Workers as local OS processes (each in its own session/process group)."""

    kind = "process"

    def __init__(self, s: AgentSettings) -> None:
        self.s = s
        self.workers: dict[str, ManagedWorker] = {}
        self._popen: dict[str, subprocess.Popen] = {}
        self.log_dir = os.environ.get("DTQ_AGENT_WORKER_LOG_DIR")

    def _env(self, name: str, capacity: int) -> dict[str, str]:
        env = dict(os.environ)
        env.update({
            "DTQ_BROKER_URL": self.s.worker_broker_url,
            "DTQ_CLUSTER_TOKEN": self.s.cluster_token.get_secret_value(),
            "DTQ_WORKER_NAME": name,
            "DTQ_WORKER_CAPACITY": str(capacity),
            "DTQ_AGENT_ID": self.s.agent_id,
            "DTQ_LOG_LEVEL": self.s.worker_log_level,
            "DTQ_GRACEFUL_TIMEOUT_S": str(self.s.worker_graceful_timeout_s),
            "PYTHONPATH": str(BACKEND_ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
        })
        for key in ("DTQ_PORT", "DTQ_HOST", "DTQ_AGENT_TOKEN", "DTQ_ADMIN_TOKEN", "DTQ_DATABASE_URL"):
            env.pop(key, None)  # workers never receive DB credentials or other components' secrets
        return env

    async def start(self, capacity: int) -> ManagedWorker:
        name = new_worker_name()
        out: Any = None
        if self.log_dir:
            Path(self.log_dir).mkdir(parents=True, exist_ok=True)
            out = open(Path(self.log_dir) / f"{name}.log", "ab")
        popen = subprocess.Popen(
            [self.s.python_executable or sys.executable, "-m", "dtq", "worker"],
            env=self._env(name, capacity), cwd=str(BACKEND_ROOT), stdout=out, stderr=subprocess.STDOUT if out else None,
            start_new_session=(os.name == "posix"),
        )
        if out is not None:
            out.close()
        w = ManagedWorker(name=name, handle=str(popen.pid), capacity=capacity, started_at=time.time(),
                          state="running")
        self.workers[name] = w
        self._popen[name] = popen
        return w

    async def refresh(self) -> None:
        now = time.time()
        for name, w in self.workers.items():
            p = self._popen.get(name)
            if p is None or w.state == "exited":
                continue
            code = p.poll()
            if code is not None:
                w.state, w.exit_code, w.exited_at = "exited", code, now
            elif w.paused_until and now >= w.paused_until:
                w.paused_until = None
                w.state = "stopping" if w.stop_requested_at else "running"

    def _get(self, name: str) -> tuple[ManagedWorker, subprocess.Popen]:
        if name not in self.workers or name not in self._popen:
            raise BackendError(404, "unknown_worker", f"worker {name} is not managed by this agent")
        return self.workers[name], self._popen[name]

    def _signal_group(self, popen: subprocess.Popen, sig: int) -> None:
        if os.name == "posix":
            os.killpg(os.getpgid(popen.pid), sig)
        elif sig == signal.SIGTERM:
            popen.terminate()
        else:
            popen.kill()

    async def stop(self, name: str, timeout_s: float) -> None:
        w, p = self._get(name)
        if w.state == "exited":
            return
        w.state, w.stop_requested_at = "stopping", time.time()
        p.send_signal(signal.SIGTERM)  # only the worker itself: it drains its own children

        async def escalate() -> None:
            await asyncio.sleep(timeout_s + 15)
            if p.poll() is None:
                log.warning("worker %s ignored SIGTERM; killing", name)
                self._signal_group(p, signal.SIGKILL)

        asyncio.create_task(escalate())

    async def kill(self, name: str) -> None:
        w, p = self._get(name)
        if p.poll() is None:
            self._signal_group(p, signal.SIGKILL)  # whole group: no orphaned task processes

    async def pause(self, name: str, seconds: float) -> None:
        w, p = self._get(name)
        if os.name != "posix":
            raise BackendError(501, "unsupported", "pause requires POSIX signals or the docker backend")
        if p.poll() is not None:
            raise BackendError(409, "not_running", f"worker {name} is not running")
        self._signal_group(p, signal.SIGSTOP)
        w.state, w.paused_until = "paused", time.time() + seconds

        async def resume() -> None:
            await asyncio.sleep(seconds)
            if p.poll() is None:
                self._signal_group(p, signal.SIGCONT)
            await self.refresh()

        asyncio.create_task(resume())

    async def cleanup(self, keep_exited_s: float = 120) -> None:
        now = time.time()
        for name in [n for n, w in self.workers.items()
                     if w.state == "exited" and w.exited_at and now - w.exited_at > keep_exited_s]:
            self.workers.pop(name, None)
            self._popen.pop(name, None)

    async def shutdown_all(self, timeout_s: float = 10) -> None:
        for name, p in self._popen.items():
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
        deadline = time.time() + timeout_s
        while time.time() < deadline and any(p.poll() is None for p in self._popen.values()):
            await asyncio.sleep(0.2)
        for p in self._popen.values():
            if p.poll() is None:
                self._signal_group(p, signal.SIGKILL)

    async def restart_service(self, service: str) -> None:
        raise BackendError(501, "unsupported", "service restart requires the docker backend")


class DockerBackend:
    """Workers as Docker containers created through the Docker Engine API."""

    kind = "docker"

    def __init__(self, s: AgentSettings) -> None:
        import docker  # imported lazily: only the agent needs the Docker SDK

        self.s = s
        self.client = docker.from_env(version="auto")
        self.workers: dict[str, ManagedWorker] = {}
        self.labels = {"dtq.managed": "true", "dtq.agent_id": s.agent_id}

    def _filters(self) -> dict:
        return {"label": [f"{k}={v}" for k, v in self.labels.items()]}

    async def adopt(self) -> None:
        """Re-attach to worker containers created by a previous incarnation of this agent."""
        containers = await asyncio.to_thread(self.client.containers.list, all=True, filters=self._filters())
        for c in containers:
            name = c.labels.get("dtq.worker_name", c.name)
            self.workers[name] = ManagedWorker(
                name=name, handle=c.id, capacity=int(c.labels.get("dtq.capacity", "1")),
                started_at=time.time(), state="running" if c.status == "running" else "exited",
            )
        if containers:
            log.info("adopted %d existing worker container(s)", len(containers))

    async def start(self, capacity: int) -> ManagedWorker:
        name = new_worker_name()
        kwargs: dict[str, Any] = dict(
            image=self.s.worker_image, command=["python", "-m", "dtq", "worker"], name=f"dtq-{name}",
            hostname=name, detach=True, init=True, network=self.s.docker_network,
            labels=self.labels | {"dtq.worker_name": name, "dtq.capacity": str(capacity)},
            environment={
                "DTQ_BROKER_URL": self.s.worker_broker_url,
                "DTQ_CLUSTER_TOKEN": self.s.cluster_token.get_secret_value(),
                "DTQ_WORKER_NAME": name, "DTQ_WORKER_CAPACITY": str(capacity),
                "DTQ_AGENT_ID": self.s.agent_id, "DTQ_LOG_LEVEL": self.s.worker_log_level,
                "DTQ_LOG_FORMAT": self.s.log_format,
                "DTQ_GRACEFUL_TIMEOUT_S": str(self.s.worker_graceful_timeout_s),
            },
            restart_policy={"Name": "no"},
            stop_signal="SIGTERM",
        )
        if self.s.worker_cpus > 0:
            kwargs["nano_cpus"] = int(self.s.worker_cpus * 1e9)
        if self.s.worker_memory_mb > 0:
            kwargs["mem_limit"] = f"{self.s.worker_memory_mb}m"
        container = await asyncio.to_thread(self.client.containers.run, **kwargs)
        w = ManagedWorker(name=name, handle=container.id, capacity=capacity, started_at=time.time(),
                          state="starting")
        self.workers[name] = w
        return w

    async def refresh(self) -> None:
        containers = await asyncio.to_thread(self.client.containers.list, all=True, filters=self._filters())
        seen = set()
        now = time.time()
        for c in containers:
            name = c.labels.get("dtq.worker_name", c.name)
            seen.add(name)
            w = self.workers.get(name)
            if w is None:
                continue
            status = c.status
            if status == "running":
                w.state = "stopping" if w.stop_requested_at else "running"
            elif status == "paused":
                w.state = "paused"
            elif status in ("exited", "dead"):
                if w.state != "exited":
                    w.exited_at = now
                w.state = "exited"
                w.exit_code = c.attrs.get("State", {}).get("ExitCode")
            elif status == "created":
                w.state = "starting"
        for name, w in self.workers.items():
            if name not in seen and w.state != "exited":
                w.state, w.exited_at = "exited", now

    def _container(self, name: str):
        w = self.workers.get(name)
        if w is None:
            raise BackendError(404, "unknown_worker", f"worker {name} is not managed by this agent")
        return w, self.client.containers.get(w.handle)

    async def stop(self, name: str, timeout_s: float) -> None:
        w, c = await asyncio.to_thread(self._container, name)
        w.state, w.stop_requested_at = "stopping", time.time()
        asyncio.create_task(asyncio.to_thread(c.stop, timeout=int(timeout_s) + 15))

    async def kill(self, name: str) -> None:
        w, c = await asyncio.to_thread(self._container, name)
        await asyncio.to_thread(c.kill)

    async def pause(self, name: str, seconds: float) -> None:
        w, c = await asyncio.to_thread(self._container, name)
        await asyncio.to_thread(c.pause)
        w.state, w.paused_until = "paused", time.time() + seconds

        async def resume() -> None:
            await asyncio.sleep(seconds)
            try:
                await asyncio.to_thread(c.unpause)
            except Exception as exc:  # container may have been removed meanwhile
                log.warning("unpause of %s failed: %s", name, exc)
            w.paused_until = None

        asyncio.create_task(resume())

    async def cleanup(self, keep_exited_s: float = 120) -> None:
        now = time.time()
        for name, w in list(self.workers.items()):
            if w.state == "exited" and w.exited_at and now - w.exited_at > keep_exited_s:
                try:
                    c = await asyncio.to_thread(self.client.containers.get, w.handle)
                    await asyncio.to_thread(c.remove, force=True)
                except Exception:
                    pass
                self.workers.pop(name, None)

    async def shutdown_all(self, timeout_s: float = 10) -> None:
        containers = await asyncio.to_thread(self.client.containers.list, all=True, filters=self._filters())

        def stop_remove(c) -> None:
            try:
                c.stop(timeout=int(timeout_s))
            finally:
                c.remove(force=True)

        await asyncio.gather(*(asyncio.to_thread(stop_remove, c) for c in containers), return_exceptions=True)

    async def restart_service(self, service: str) -> None:
        containers = await asyncio.to_thread(
            self.client.containers.list,
            filters={"label": [f"com.docker.compose.project={self.s.compose_project}",
                               f"com.docker.compose.service={service}"]},
        )
        if not containers:
            raise BackendError(404, "unknown_service", f"no running container for service {service}")

        async def later() -> None:
            await asyncio.sleep(0.5)  # let the HTTP response go out first
            for c in containers:
                await asyncio.to_thread(c.restart, timeout=5)

        asyncio.create_task(later())


def make_backend(s: AgentSettings):
    return DockerBackend(s) if s.agent_backend == "docker" else ProcessBackend(s)
