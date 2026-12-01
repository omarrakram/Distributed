"""WebSocket fan-out of live system data to dashboards.

* ``events``  – new ``system_events`` rows, pushed ~250 ms after a NOTIFY (debounced batches)
* ``metrics`` / ``workers`` / ``scaling`` – snapshots every ``DTQ_WS_INTERVAL_S`` while clients are connected
Snapshots are computed once per interval and shared by all clients.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from dtq.common.pg_listener import listen_forever
from dtq.db import events_repo
from dtq.db.pool import dumps

log = logging.getLogger("dtq.api.ws")


class Hub:
    def __init__(self, state) -> None:
        self.st = state
        self.clients: set[WebSocket] = set()
        self.last_event_id = 0
        self._event_flag = asyncio.Event()
        self._tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        self.last_event_id = await events_repo.last_id(self.st.pool)
        self._tasks = [
            asyncio.create_task(listen_forever(self.st.settings.database_url, "dtq_events",
                                               lambda _p: self._event_flag.set())),
            asyncio.create_task(self._event_pump()),
            asyncio.create_task(self._snapshot_loop()),
        ]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        for ws in list(self.clients):
            with contextlib.suppress(Exception):
                await ws.close()

    async def _send(self, ws: WebSocket, message: dict[str, Any]) -> bool:
        try:
            await asyncio.wait_for(ws.send_text(dumps(message)), timeout=5)
            return True
        except Exception:  # noqa: BLE001 - slow or closed client
            self.clients.discard(ws)
            return False

    async def broadcast(self, message: dict[str, Any]) -> None:
        if self.clients:
            await asyncio.gather(*(self._send(ws, message) for ws in list(self.clients)))

    async def _event_pump(self) -> None:
        while True:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._event_flag.wait(), timeout=2.0)
            self._event_flag.clear()
            await asyncio.sleep(0.25)  # debounce bursts into one frame
            try:
                rows = await events_repo.query(self.st.pool, after_id=self.last_event_id, limit=500)
                if rows:
                    self.last_event_id = rows[-1]["id"]
                    await self.broadcast({"type": "events", "items": rows})
            except Exception:
                log.exception("event pump failed")
                await asyncio.sleep(1)

    async def snapshot(self) -> dict[str, Any]:
        from dtq.api.metrics import summary
        from dtq.api.routes.scaling import scaling_snapshot
        from dtq.api.routes.workers import enrich_with_agents
        from dtq.db import workers_repo

        metrics = await summary(self.st.pool)
        workers = await enrich_with_agents(self.st, await workers_repo.list_workers(self.st.pool))
        scaling = await scaling_snapshot(self.st)
        return {"metrics": metrics, "workers": workers, "scaling": scaling}

    async def _snapshot_loop(self) -> None:
        while True:
            await asyncio.sleep(self.st.settings.ws_interval_s)
            if not self.clients:
                continue
            try:
                snap = await self.snapshot()
                await self.broadcast({"type": "metrics", "data": snap["metrics"]})
                await self.broadcast({"type": "workers", "data": snap["workers"]})
                await self.broadcast({"type": "scaling", "data": snap["scaling"]})
            except Exception:
                log.exception("snapshot failed")

    async def handle(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)
        try:
            await ws.send_text(dumps({"type": "hello", "server_time": datetime.now(timezone.utc),
                                      "last_event_id": self.last_event_id}))
            snap = await self.snapshot()
            for kind in ("metrics", "workers", "scaling"):
                await ws.send_text(dumps({"type": kind, "data": snap[kind]}))
            while True:
                msg = await ws.receive_json()
                if isinstance(msg, dict) and msg.get("type") == "ping":
                    await ws.send_text(dumps({"type": "pong", "server_time": datetime.now(timezone.utc)}))
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001
            log.debug("websocket closed: %s", exc)
        finally:
            self.clients.discard(ws)
