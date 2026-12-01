"""Public API service (producer + control plane + live dashboard feed)."""

from __future__ import annotations

import contextlib
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware

from dtq import __version__
from dtq.agent.client import AgentClient
from dtq.api.demo import DemoRunner
from dtq.api.deps import ApiState
from dtq.api.routes import demo, observability, scaling, tasks, workers
from dtq.api.websocket import Hub
from dtq.common.config import ApiSettings
from dtq.common.http import install_error_handlers
from dtq.db import events_repo
from dtq.db.migrate import wait_for_schema
from dtq.db.pool import create_pool

log = logging.getLogger("dtq.api")

MAX_BODY_BYTES = 8 * 1024 * 1024


def create_app(settings: ApiSettings | None = None) -> FastAPI:
    settings = settings or ApiSettings()
    st = ApiState(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        st.pool = await create_pool(settings.database_url, settings.db_pool_min, settings.db_pool_max)
        await wait_for_schema(st.pool)
        st.agents = AgentClient(settings.agent_url_list, settings.agent_token.get_secret_value(),
                                settings.request_timeout_s)
        st.broker = httpx.AsyncClient(base_url=settings.broker_url, timeout=settings.request_timeout_s,
                                      headers={"X-Cluster-Token": settings.cluster_token.get_secret_value()})
        st.hub = Hub(st)
        await st.hub.start()
        st.demo = DemoRunner(st)
        await events_repo.emit(st.pool, "INFO", "api", "api.started", f"API service started (v{__version__})")
        log.info("api ready")
        try:
            yield
        finally:
            await st.hub.stop()
            if st.demo.current and not st.demo.current.done():
                st.demo.current.cancel()
            await st.agents.close()
            await st.broker.aclose()
            with contextlib.suppress(Exception):
                await events_repo.emit(st.pool, "INFO", "api", "api.stopped", "API service stopped")
            await st.pool.close()

    app = FastAPI(title="Distributed Task Queue API", version=__version__, lifespan=lifespan,
                  description="Custom fault-tolerant task broker with dynamic worker scaling.")
    app.state.api = st
    install_error_handlers(app)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_methods=["*"],
                       allow_headers=["*"], expose_headers=["Idempotent-Replayed"])

    @app.middleware("http")
    async def limit_body(request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
            from fastapi.responses import JSONResponse

            from dtq.common.http import error_body
            return JSONResponse(error_body("payload_too_large", f"request body exceeds {MAX_BODY_BYTES} bytes"),
                                status_code=413)
        return await call_next(request)

    for module in (tasks, workers, scaling, observability, demo):
        app.include_router(module.router)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await st.hub.handle(ws)

    @app.websocket("/api/v1/ws")
    async def ws_endpoint_v1(ws: WebSocket):
        await st.hub.handle(ws)

    return app
