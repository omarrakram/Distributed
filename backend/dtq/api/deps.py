"""Shared state and FastAPI dependencies of the API service."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import asyncpg
import httpx
from fastapi import Header, Request

from dtq.agent.client import AgentClient
from dtq.common.config import ApiSettings
from dtq.common.http import ServiceError, tokens_equal


@dataclass
class ApiState:
    settings: ApiSettings
    pool: asyncpg.Pool | None = None
    agents: AgentClient | None = None
    broker: httpx.AsyncClient | None = None
    hub: Any = None
    demo: Any = None
    extras: dict[str, Any] = field(default_factory=dict)


def get_state(request: Request) -> ApiState:
    return request.app.state.api


async def require_admin(request: Request, x_admin_token: str | None = Header(default=None)) -> None:
    st: ApiState = request.app.state.api
    if not tokens_equal(x_admin_token, st.settings.admin_token):
        raise ServiceError(401, "admin_required", "this control requires a valid X-Admin-Token")


async def require_demo_admin(request: Request, x_admin_token: str | None = Header(default=None)) -> None:
    st: ApiState = request.app.state.api
    if not st.settings.demo_mode:
        raise ServiceError(403, "demo_mode_disabled",
                           "fault injection and demo controls are disabled (DTQ_DEMO_MODE=false)")
    await require_admin(request, x_admin_token)
