"""Client for one or more worker agents (used by the autoscaler and the API)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import httpx

LIVE_STATES = ("starting", "running", "paused", "stopping")


@dataclass
class AgentInventory:
    url: str
    ok: bool
    agent_id: str | None = None
    backend: str | None = None
    max_workers: int = 0
    workers: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    @property
    def live(self) -> list[dict[str, Any]]:
        return [w for w in self.workers if w["state"] in LIVE_STATES]

    @property
    def free_capacity(self) -> int:
        return max(0, self.max_workers - len(self.live))


class AgentError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class AgentClient:
    def __init__(self, urls: list[str], token: str, timeout_s: float = 10.0) -> None:
        self.urls = urls
        self._http = httpx.AsyncClient(headers={"X-Agent-Token": token}, timeout=timeout_s)

    async def close(self) -> None:
        await self._http.aclose()

    async def _call(self, method: str, url: str, json: dict | None = None) -> dict:
        resp = await self._http.request(method, url, json=json)
        if resp.status_code >= 300:
            try:
                msg = resp.json().get("error", {}).get("message", resp.text)
            except ValueError:
                msg = resp.text
            raise AgentError(resp.status_code, msg)
        return resp.json()

    async def inventory(self, url: str) -> AgentInventory:
        try:
            data = await self._call("GET", f"{url}/v1/workers")
            return AgentInventory(url=url, ok=True, agent_id=data["agent_id"], backend=data["backend"],
                                  max_workers=data["max_workers"], workers=data["workers"])
        except (httpx.HTTPError, AgentError, KeyError, ValueError) as exc:
            return AgentInventory(url=url, ok=False, error=str(exc) or type(exc).__name__)

    async def inventories(self) -> list[AgentInventory]:
        return list(await asyncio.gather(*(self.inventory(u) for u in self.urls)))

    async def start(self, url: str, count: int, capacity: int) -> list[dict]:
        data = await self._call("POST", f"{url}/v1/workers", {"count": count, "capacity": capacity})
        return data["started"]

    async def stop(self, url: str, name: str, timeout_s: float) -> dict:
        return await self._call("POST", f"{url}/v1/workers/{name}/stop", {"timeout_s": timeout_s})

    async def kill(self, url: str, name: str) -> dict:
        return await self._call("POST", f"{url}/v1/workers/{name}/kill")

    async def pause(self, url: str, name: str, seconds: float) -> dict:
        return await self._call("POST", f"{url}/v1/workers/{name}/pause", {"seconds": seconds})

    async def restart_service(self, url: str, service: str) -> dict:
        return await self._call("POST", f"{url}/v1/services/{service}/restart")

    async def locate(self, agent_id: str | None, name: str) -> str | None:
        """URL of the agent managing worker `name` (optionally constrained to `agent_id`)."""
        for inv in await self.inventories():
            if not inv.ok or (agent_id and inv.agent_id != agent_id):
                continue
            if any(w["name"] == name for w in inv.workers):
                return inv.url
        return None
