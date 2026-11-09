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
from av.video.reformatter import VideoReformatter

if TYPE_CHECKING:
    from app.streaming.manager import StreamManager

VIDEO_CLOCK_RATE = 90_000
VIDEO_TIME_BASE = Fraction(1, VIDEO_CLOCK_RATE)


def target_size(width: int, height: int, max_side: int) -> tuple[int, int]:
    """Scale so the long side is at most `max_side`; keep aspect ratio and even dimensions."""
    scale = min(1.0, max_side / max(width, height))
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


def scale_frame(frame: VideoFrame, max_side: int, reformatter: VideoReformatter) -> VideoFrame:
    """Return a NEW yuv420p frame no larger than `max_side`.

    The source frame is shared by every relay consumer, possibly in other threads, so it must
    never be mutated — and `frame.reformat()` must NOT be used: PyAV caches one swscale context
    on the frame object, and two threads scaling the same frame through it crash the process
    (access violation in swscale). Each caller passes its own `reformatter` instead.
    """
    width, height = target_size(frame.width, frame.height, max_side)
    out = reformatter.reformat(frame, width=width, height=height, format="yuv420p")
    if out is frame:  # PyAV returns the same object when nothing changes: copy it
        out = VideoFrame(width, height, "yuv420p")
        for dst, src in zip(out.planes, frame.planes, strict=True):
            dst.update(bytes(src))
    return out


class FramePacer:
    """Picks which source frames to forward to reach a target rate.

    Sending slots follow a fixed schedule (next slot = previous slot + interval), not "time since
    the last frame sent", so source jitter does not lower the output rate: a jittery 30 fps
    source gives a steady 15 fps. A frame up to a quarter interval early still takes its slot.
    After a gap (no frames for more than one interval) the schedule restarts, so it never bursts.
    """

    def __init__(self, fps: float) -> None:
        self._interval = 1.0 / fps
        self._early = self._interval / 4
        self._next_due: float | None = None

    def should_send(self, now: float) -> bool:
        if self._next_due is not None and now < self._next_due - self._early:
            return False
        if self._next_due is None or now - self._next_due > self._interval:
            self._next_due = now + self._interval  # first frame, or catching up after a gap
        else:
            self._next_due += self._interval
        return True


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
        self._pacer = FramePacer(fps)
        # Own scaler per viewer: never shared across threads (see scale_frame).
        self._reformatter = VideoReformatter()
        self._source: MediaStreamTrack | None = None
        self._generation = -1
        self._start = time.monotonic()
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
            if not self._pacer.should_send(now):
                continue

            out = await asyncio.to_thread(scale_frame, frame, self._max_side, self._reformatter)
            out.pts = int((now - self._start) * VIDEO_CLOCK_RATE)
            out.time_base = VIDEO_TIME_BASE
            self.frames_sent += 1
            return out

    def stop(self) -> None:
        self._drop_source()
        super().stop()
