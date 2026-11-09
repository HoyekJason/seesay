"""Loopback helpers: aiortc peers that play the phone (publisher) and the dashboard (viewer)."""

import asyncio
import contextlib
import time
from collections.abc import Callable
from fractions import Fraction

from aiortc import RTCConfiguration, RTCPeerConnection
from aiortc.mediastreams import MediaStreamError, MediaStreamTrack
from av import VideoFrame

from app.streaming.manager import StreamManager


class SyntheticVideoTrack(MediaStreamTrack):
    """Flat-colour frames at a fixed size and rate (no camera, no numpy)."""

    kind = "video"

    def __init__(self, width: int = 1280, height: int = 720, fps: int = 30) -> None:
        super().__init__()
        self.width, self.height, self.fps = width, height, fps
        self._start: float | None = None
        self._count = 0

    async def recv(self) -> VideoFrame:
        if self._start is None:
            self._start = time.monotonic()
        self._count += 1
        delay = self._start + self._count / self.fps - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        frame = VideoFrame(self.width, self.height, "yuv420p")
        for i, plane in enumerate(frame.planes):
            plane.update(bytes([(self._count * 3 + i * 60) % 256]) * plane.buffer_size)
        frame.pts = self._count * (90_000 // self.fps)
        frame.time_base = Fraction(1, 90_000)
        return frame


def new_pc() -> RTCPeerConnection:
    return RTCPeerConnection(RTCConfiguration(iceServers=[]))


async def connect_publisher(manager: StreamManager, session_id, track: MediaStreamTrack):
    pc = new_pc()
    pc.addTransceiver(track, direction="sendonly")
    await pc.setLocalDescription(await pc.createOffer())
    answer = await manager.publish(session_id, pc.localDescription)
    await pc.setRemoteDescription(answer)
    return pc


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
