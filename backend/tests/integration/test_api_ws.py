"""WebSocket feed: a real uvicorn server and a real WebSocket client."""

import asyncio
import json
import socket

import uvicorn
from websockets.asyncio.client import connect

from dtq.api.app import create_app
from dtq.db import events_repo
from tests.conftest import api_settings


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_websocket_streams_snapshots_and_new_events(pool, database_url):
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(api_settings(database_url, ws_interval_s=0.5)),
                                           host="127.0.0.1", port=port, log_config=None, lifespan="on"))
    serve = asyncio.create_task(server.serve())
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.05)
        async with connect(f"ws://127.0.0.1:{port}/ws") as ws:
            kinds = [json.loads(await ws.recv())["type"] for _ in range(4)]
            assert kinds == ["hello", "metrics", "workers", "scaling"]
            await events_repo.emit(pool, "WARNING", "test", "test.ping", "hello over websocket")
            async def next_events():
                while True:
                    msg = json.loads(await ws.recv())
                    if msg["type"] == "events":
                        return msg
            msg = await asyncio.wait_for(next_events(), timeout=10)
            assert msg["items"][-1]["message"] == "hello over websocket"
            await ws.send(json.dumps({"type": "ping"}))
            async def pong():
                while json.loads(await ws.recv())["type"] != "pong":
                    pass
            await asyncio.wait_for(pong(), timeout=5)
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve, timeout=10)
