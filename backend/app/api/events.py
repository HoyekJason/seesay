"""WS /ws/events — live events for the dashboard (stream state now; frames and answers later).

On connect the client first receives a `stream.state` snapshot, then every bus event.
"""

import asyncio
import contextlib

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter(tags=["events"])


@router.websocket("/ws/events")
async def events(ws: WebSocket) -> None:
    await ws.accept()
    bus = ws.app.state.bus
    streams = ws.app.state.streams

    async def drain_client() -> None:
        # We never expect messages, but reading is how a client disconnect is noticed.
        while True:
            await ws.receive_text()

    async with bus.subscribe() as queue:
        reader = asyncio.create_task(drain_client())
        try:
            await ws.send_json({"type": "stream.state", **streams.snapshot()})
            while not reader.done():
                getter = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({getter, reader}, return_when=asyncio.FIRST_COMPLETED)
                if getter not in done:
                    getter.cancel()
                    break
                await ws.send_json(getter.result())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                await reader
