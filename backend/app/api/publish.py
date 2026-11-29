"""WS /ws/publish?session_id=<uuid> — the phone sends still pictures (JPEG) as a live stream.

Why a WebSocket and not WebRTC: the phone app runs in Expo Go, which cannot load a native
WebRTC module. The pictures are fed into a video track (streaming/stills.py), so the frame
grabber and the dashboard's WebRTC viewer work as before.

Protocol
  phone  -> text    {"type": "hello", "now_ms": <phone clock, epoch ms>}        (optional, first)
  server -> text    {"type": "hello", "max_frame_bytes": n, "max_side": n, "offset_ms": n}
  phone  -> binary  8 bytes big-endian capture time (phone clock, epoch ms) + JPEG bytes
  server -> text    {"type": "ack", "seq": n, "bytes": n, "width": w, "height": h}
                 or {"type": "error", "seq": n, "reason": "too_large" | "not_jpeg" | "bad_frame"}

Settings (0.9.0, streaming/phone_settings.py)
  phone  -> text    {"type": "settings", "settings": {...}}         its current settings
  server -> text    {"type": "settings.set", "id": "...", "changes": {...}}   from the dashboard
  phone  -> text    {"type": "settings.applied", "id": "...", "settings": {...} | "error": "..."}

The phone sends the next picture only after the ack for the previous one (one at a time), so a
slow network lowers the frame rate instead of building a backlog. A new connection for the same
or another session replaces the current publisher; reconnecting with the same session id
continues that session. Nothing is written to disk.

Close codes: 4400 bad session id, 4404 unknown session, 4401 token required (core/auth.py).
"""

import asyncio
import contextlib
import json
import logging
import struct
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect

from app.core.config import Settings, get_settings
from app.database.repositories import sessions as sessions_repo
from app.streaming.manager import StreamManager
from app.streaming.phone_settings import PhoneSettingsHub
from app.streaming.stills import StillDecodeError, decode_still

router = APIRouter(tags=["publish"])
logger = logging.getLogger(__name__)

HEADER = struct.Struct(">Q")  # capture time, epoch ms
MAX_CLOCK_SKEW = timedelta(hours=24)

WsSessionLookup = Callable[[UUID], Awaitable[bool]]


def get_ws_session_lookup(ws: WebSocket) -> WsSessionLookup:
    """Returns `exists(session_id)`; tests override this to run without a database."""

    async def exists(session_id: UUID) -> bool:
        async with ws.app.state.session_factory() as db:
            return await sessions_repo.session_exists(db, session_id)

    return exists


@router.websocket("/ws/publish")
async def publish(
    ws: WebSocket,
    session_exists: Annotated[WsSessionLookup, Depends(get_ws_session_lookup)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    await ws.accept()
    try:
        session_id = UUID(ws.query_params.get("session_id", ""))
    except ValueError:
        await ws.close(code=4400, reason="session_id must be a UUID")
        return
    if not await session_exists(session_id):
        await ws.close(code=4404, reason="unknown session")
        return

    streams: StreamManager = ws.app.state.streams
    publisher = await streams.publish_stills(session_id)
    # Phone clock -> server clock. Estimated from the hello message (includes one network hop,
    # a few ms on a LAN); zero if the phone sends no hello.
    offset = timedelta(0)
    seq = 0

    async def close_when_replaced() -> None:
        # Another connection took over this stream: close this socket at once, even while it
        # is idle, so the phone's older connection does not linger.
        await publisher.done.wait()
        if publisher.replaced:
            with contextlib.suppress(RuntimeError):
                await ws.close(code=4409, reason="replaced by a newer connection")

    watcher = asyncio.create_task(close_when_replaced())
    # The dashboard's settings changes are sent on this socket too: one sender at a time.
    send_lock = asyncio.Lock()

    async def send(message: dict) -> None:
        async with send_lock:
            await ws.send_json(message)

    hub: PhoneSettingsHub | None = getattr(ws.app.state, "phone", None)
    if hub is not None:
        hub.attach(publisher, send)
    try:
        while not publisher.closed:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("text") is not None:
                offset = await _on_text(send, message["text"], settings, offset, hub)
                continue
            data = message.get("bytes")
            if data is None:
                continue
            seq += 1
            if len(data) > settings.publish_max_frame_bytes + HEADER.size:
                await send({"type": "error", "seq": seq, "reason": "too_large"})
                continue
            if len(data) <= HEADER.size:
                await send({"type": "error", "seq": seq, "reason": "bad_frame"})
                continue
            received_at = datetime.now(UTC)
            (captured_ms,) = HEADER.unpack_from(data)
            jpeg = data[HEADER.size :]
            started = time.perf_counter()
            try:
                frame = await asyncio.to_thread(decode_still, jpeg, settings.publish_max_side)
            except StillDecodeError:
                await send({"type": "error", "seq": seq, "reason": "not_jpeg"})
                continue
            captured_at = _capture_time(captured_ms, offset, received_at)
            streams.push_still(publisher, frame, len(jpeg), captured_at)
            await send(
                {
                    "type": "ack",
                    "seq": seq,
                    "bytes": len(jpeg),
                    "width": frame.width,
                    "height": frame.height,
                    "decode_ms": round((time.perf_counter() - started) * 1000, 1),
                }
            )
    except (WebSocketDisconnect, RuntimeError):
        pass  # the phone went away
    finally:
        if hub is not None:
            hub.detach(publisher)
        await streams.close_publisher(publisher, "closed")
        with contextlib.suppress(asyncio.CancelledError):
            await watcher  # `done` is set now, so it finishes by itself


async def _on_text(
    send: Callable[[dict], Awaitable[None]],
    text: str,
    settings: Settings,
    offset: timedelta,
    hub: PhoneSettingsHub | None,
) -> timedelta:
    try:
        message = json.loads(text)
    except json.JSONDecodeError:
        return offset
    if not isinstance(message, dict):
        return offset
    kind = message.get("type")
    if kind == "settings" and hub is not None:
        hub.report(message.get("settings"))
        return offset
    if kind == "settings.applied" and hub is not None:
        hub.applied(message.get("id"), message.get("settings"), message.get("error"))
        return offset
    if kind != "hello":
        return offset
    now_ms = message.get("now_ms")
    if isinstance(now_ms, int | float):
        phone_now = datetime.fromtimestamp(now_ms / 1000, UTC)
        candidate = datetime.now(UTC) - phone_now
        if abs(candidate) < MAX_CLOCK_SKEW:
            offset = candidate
    await send(
        {
            "type": "hello",
            "max_frame_bytes": settings.publish_max_frame_bytes,
            "max_side": settings.publish_max_side,
            "offset_ms": round(offset.total_seconds() * 1000),
        }
    )
    return offset


def _capture_time(captured_ms: int, offset: timedelta, received_at: datetime) -> datetime:
    """Capture time on the server's clock; never later than the moment the frame arrived, and
    replaced by the arrival time when the phone's value is not plausible."""
    try:
        captured = datetime.fromtimestamp(captured_ms / 1000, UTC) + offset
    except (OverflowError, OSError, ValueError):
        return received_at
    if captured > received_at or received_at - captured > timedelta(minutes=5):
        return received_at
    return captured
