"""Loopback helpers: aiortc peers that play the phone (publisher) and the dashboard (viewer)."""

import asyncio
import contextlib
import time
from collections.abc import Callable
from datetime import UTC, datetime

from aiortc import RTCConfiguration, RTCPeerConnection
from aiortc.mediastreams import MediaStreamError, MediaStreamTrack
from av import VideoFrame

from app.streaming.manager import StreamManager


def new_pc() -> RTCPeerConnection:
    return RTCPeerConnection(RTCConfiguration(iceServers=[]))


class StillsFeeder:
    """Plays the phone: pushes still pictures into a still-picture publisher at a steady rate."""

    def __init__(
        self, manager: StreamManager, width: int = 1280, height: int = 720, fps: float = 15
    ):
        self._manager, self._size, self._interval = manager, (width, height), 1 / fps
        self.publisher = None
        self._task: asyncio.Task[None] | None = None

    async def start(self, session_id) -> "StillsFeeder":
        self.publisher = await self._manager.publish_stills(session_id)
        self._task = asyncio.create_task(self._run())
        return self

    async def _run(self) -> None:
        width, height = self._size
        count = 0
        while not self.publisher.closed:
            count += 1
            frame = VideoFrame(width, height, "bgr24")
            frame.planes[0].update(bytes([(count * 7) % 256]) * frame.planes[0].buffer_size)
            self._manager.push_still(self.publisher, frame, 1000, datetime.now(UTC))
            await asyncio.sleep(self._interval)

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        if self.publisher is not None:
            await self._manager.close_publisher(self.publisher, "closed")


class Watcher:
    """A receive-only peer that records the size of every decoded frame."""

    def __init__(self) -> None:
        self.pc = new_pc()
        self.sizes: list[tuple[int, int]] = []
        self._reader: asyncio.Task[None] | None = None

        @self.pc.on("track")
        def on_track(track: MediaStreamTrack) -> None:
            self._reader = asyncio.create_task(self._read(track))

    async def _read(self, track: MediaStreamTrack) -> None:
        with contextlib.suppress(MediaStreamError):
            while True:
                frame = await track.recv()
                self.sizes.append((frame.width, frame.height))

    async def connect(self, manager: StreamManager, session_id=None) -> None:
        self.pc.addTransceiver("video", direction="recvonly")
        await self.pc.setLocalDescription(await self.pc.createOffer())
        answer = await manager.watch(self.pc.localDescription, session_id=session_id)
        await self.pc.setRemoteDescription(answer)

    async def close(self) -> None:
        await self.pc.close()
        if self._reader is not None:
            self._reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader


async def wait_until(condition: Callable[[], bool], limit_s: float = 20.0, what: str = "") -> None:
    deadline = time.monotonic() + limit_s
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out after {limit_s}s waiting for {what or condition}")
        await asyncio.sleep(0.05)
