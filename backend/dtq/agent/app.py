"""Worker agent HTTP service (internal; X-Agent-Token).

Narrow, explicit control surface over real worker processes/containers:
list, start (bounded), graceful stop, kill (fault injection), pause (fault injection).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header
from pydantic import BaseModel, Field

from dtq import __version__
from dtq.agent.backends import BackendError, make_backend
from dtq.common.config import AgentSettings
from dtq.common.http import ServiceError, install_error_handlers, tokens_equal

log = logging.getLogger("dtq.agent")

LIVE = ("starting", "running", "paused", "stopping")


class StartRequest(BaseModel):
    count: int = Field(1, ge=1, le=8)
    capacity: int | None = Field(None, ge=1, le=32)


class StopRequest(BaseModel):
    timeout_s: float = Field(30.0, ge=0, le=600)


class PauseRequest(BaseModel):
    seconds: float = Field(20.0, ge=1, le=300)


def create_app(settings: AgentSettings | None = None) -> FastAPI:
    s = settings or AgentSettings()
    backend = make_backend(s)
    lock = asyncio.Lock()

    async def housekeeping() -> None:
        while True:
            await asyncio.sleep(3)
            try:
                await backend.refresh()
                await backend.cleanup()
            except Exception:
                log.exception("agent housekeeping failed")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if hasattr(backend, "adopt"):
            await backend.adopt()
        task = asyncio.create_task(housekeeping())
        log.info("agent %s ready (backend=%s, max_workers=%d)", s.agent_id, backend.kind, s.agent_max_workers)
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            log.info("agent stopping: shutting down managed workers")
            await backend.shutdown_all(timeout_s=8)

    app = FastAPI(title="DTQ Worker Agent", version=__version__, lifespan=lifespan)
    app.state.backend = backend
    install_error_handlers(app)

    async def require_token(x_agent_token: str | None = Header(default=None)) -> None:
        if not tokens_equal(x_agent_token, s.agent_token):
            raise ServiceError(401, "unauthorized", "missing or invalid X-Agent-Token")

    auth = [Depends(require_token)]

    def live_count() -> int:
        return sum(1 for w in backend.workers.values() if w.state in LIVE)

    async def guarded(coro):
        try:
            return await coro
        except BackendError as exc:
            raise ServiceError(exc.status, exc.code, exc.message) from None

    @app.get("/health")
    async def health():
        return {"status": "ok", "agent_id": s.agent_id, "backend": backend.kind, "managed": live_count(),
                "max_workers": s.agent_max_workers, "version": __version__}

    @app.get("/v1/workers", dependencies=auth)
    async def list_workers():
        await backend.refresh()
        return {"agent_id": s.agent_id, "backend": backend.kind, "max_workers": s.agent_max_workers,
                "workers": [w.public() for w in backend.workers.values()]}

    @app.post("/v1/workers", dependencies=auth, status_code=201)
    async def start_workers(req: StartRequest):
        async with lock:  # serialise capacity checks
            await backend.refresh()
            if live_count() + req.count > s.agent_max_workers:
                raise ServiceError(409, "capacity_cap",
                                   f"agent cap of {s.agent_max_workers} workers would be exceeded "
                                   f"({live_count()} live, {req.count} requested)")
            started = []
            for _ in range(req.count):
                w = await guarded(backend.start(req.capacity or s.worker_default_capacity))
                log.info("started worker %s (%s)", w.name, w.handle)
                started.append(w.public())
        return {"started": started}

    @app.post("/v1/workers/{name}/stop", dependencies=auth, status_code=202)
    async def stop_worker(name: str, req: StopRequest):
        await guarded(backend.stop(name, req.timeout_s))
        log.info("graceful stop requested for %s (timeout %.0fs)", name, req.timeout_s)
        return {"name": name, "status": "stopping"}

    @app.post("/v1/workers/{name}/kill", dependencies=auth)
    async def kill_worker(name: str):
        await guarded(backend.kill(name))
        log.warning("FAULT INJECTION: killed worker %s", name)
        return {"name": name, "status": "killed"}

    @app.post("/v1/workers/{name}/pause", dependencies=auth)
    async def pause_worker(name: str, req: PauseRequest):
        await guarded(backend.pause(name, req.seconds))
        log.warning("FAULT INJECTION: paused worker %s for %.0fs", name, req.seconds)
        return {"name": name, "status": "paused", "seconds": req.seconds}

    @app.post("/v1/services/{service}/restart", dependencies=auth, status_code=202)
    async def restart_service(service: str):
        if not s.demo_mode:
            raise ServiceError(403, "demo_mode_disabled", "service restarts are only allowed in demo mode")
        if service not in s.restartable_service_list:
            raise ServiceError(403, "not_allowed", f"service {service!r} is not in the restart allow-list")
        await guarded(backend.restart_service(service))
        log.warning("restarting service %s on request", service)
        return {"service": service, "status": "restarting"}

    return app
