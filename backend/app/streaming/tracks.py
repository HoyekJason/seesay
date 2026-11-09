"""ForwardingTrack: the video track each dashboard viewer receives.

A viewer is not tied to one phone connection. Its track pulls frames from whichever publisher is
current, so when the phone stops/starts, reconnects, or a new offer replaces the old one, the
viewer's peer connection stays up and the video simply resumes (no renegotiation).

Before encoding, every frame is downscaled (long side <= VIEWER_MAX_WIDTH) and rate-limited to
VIEWER_FPS: aiortc re-encodes per viewer, so this keeps server CPU in check. Timestamps are
re-generated from this track's own clock, so switching publishers never makes them jump back.
"""

from __future__ import annotations

import asyncio
import time
from fractions import Fraction
from typing import TYPE_CHECKING
from uuid import UUID

from aiortc.mediastreams import MediaStreamError, MediaStreamTrack
from av import VideoFrame

if TYPE_CHECKING:
    from app.streaming.manager import StreamManager

VIDEO_CLOCK_RATE = 90_000
VIDEO_TIME_BASE = Fraction(1, VIDEO_CLOCK_RATE)


def target_size(width: int, height: int, max_side: int) -> tuple[int, int]:
    """Scale so the long side is at most `max_side`; keep aspect ratio and even dimensions."""
    scale = min(1.0, max_side / max(width, height))
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


def scale_frame(frame: VideoFrame, max_side: int) -> VideoFrame:
    """Return a NEW yuv420p frame no larger than `max_side` (the source frame is shared with
    other relay consumers and must never be mutated)."""
    width, height = target_size(frame.width, frame.height, max_side)
    out = frame.reformat(width=width, height=height, format="yuv420p")
    if out is frame:  # PyAV returns the same object when nothing changes: copy it
        out = VideoFrame(width, height, "yuv420p")
        for dst, src in zip(out.planes, frame.planes, strict=True):
            dst.update(bytes(src))
    return out


class ForwardingTrack(MediaStreamTrack):
    kind = "video"

    def __init__(
        self,
        manager: StreamManager,
        *,
        max_side: int,
        fps: float,
        session_id: UUID | None = None,
    ) -> None:
        super().__init__()
        self._manager = manager
        self._session_id = session_id
        self._max_side = max_side
        self._min_interval = 1.0 / fps
        self._source: MediaStreamTrack | None = None
        self._generation = -1
        self._start = time.monotonic()
        self._last_sent: float | None = None
        self.frames_sent = 0

    def _drop_source(self) -> None:
        if self._source is not None:
            self._source.stop()
            self._source = None

    async def recv(self) -> VideoFrame:
        while True:
            if self.readyState != "live":
                raise MediaStreamError
            if self._source is None or self._generation != self._manager.generation:
                self._drop_source()
                # Waits (possibly a long time) until a publisher is live.
                self._source, self._generation = await self._manager.subscribe_source(
                    self._session_id
                )
            try:
                frame = await self._source.recv()
            except MediaStreamError:  # publisher went away: wait for the next one
                self._drop_source()
                continue
            if not isinstance(frame, VideoFrame):
                continue

            now = time.monotonic()
            # 0.9: tolerate jitter so a 30 fps source gives a steady 15 fps, not 10.
            if self._last_sent is not None and now - self._last_sent < self._min_interval * 0.9:
                continue
            self._last_sent = now

            out = await asyncio.to_thread(scale_frame, frame, self._max_side)
            out.pts = int((now - self._start) * VIDEO_CLOCK_RATE)
            out.time_base = VIDEO_TIME_BASE
            self.frames_sent += 1
            return out

    def stop(self) -> None:
        self._drop_source()
        super().stop()
