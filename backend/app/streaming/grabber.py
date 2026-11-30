"""LatestFrameGrabber: keeps only the newest full-resolution frame of the live stream in memory.

Used by server-side sampling and, later, by "now" questions. It reads from an *unbuffered*
MediaRelay subscription: if this consumer is slow, the relay drops frames for it instead of
queueing them, so it can never slow down the viewers. No conversion happens here — callers
convert the frame (e.g. to an ndarray) themselves, off the event loop.

WARNING for callers: the frame object is shared with the viewer tracks, which scale it in worker
threads. Never call `frame.reformat()` / `frame.to_ndarray(...)` with a format or size change on
it from another thread — PyAV caches one swscale context on the frame and concurrent use crashes
the process. Use your own `av.video.reformatter.VideoReformatter` (see streaming/tracks.py).

Nothing is written to disk: the live stream is never recorded (CLAUDE.md rule 3).
"""

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from aiortc.mediastreams import MediaStreamError, MediaStreamTrack
from av import VideoFrame

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LatestFrame:
    frame: VideoFrame
    received_at: datetime  # wall clock (UTC) when the server got the frame
    received_monotonic: float
    # When the phone took the picture, on the server's clock (still-picture stream only).
    captured_at: datetime | None = None
    # Live pictures for a vision model only: the enrolled keeper was recognised in this
    # picture (0.10.0). The picture itself has every face blurred, the keeper's included.
    keeper_seen: bool = False

    @property
    def capture_time(self) -> datetime:
        """Best known capture time: the phone's, else the moment the frame arrived."""
        return self.captured_at or self.received_at

    def age_s(self, now_monotonic: float | None = None) -> float:
        """Seconds since the picture was taken (for "how old is this frame" answers): time
        since it arrived plus the capture-to-arrival delay."""
        now = time.monotonic() if now_monotonic is None else now_monotonic
        transit = (self.received_at - self.capture_time).total_seconds()
        return max(0.0, now - self.received_monotonic) + max(0.0, transit)


@dataclass(frozen=True, slots=True)
class StreamStats:
    fps: float
    width: int | None
    height: int | None
    frames_total: int


class LatestFrameGrabber:
    def __init__(
        self,
        track: MediaStreamTrack,
        fps_window_s: float = 2.0,
        captured_at: Callable[[VideoFrame], datetime | None] | None = None,
    ) -> None:
        self._track = track
        self._fps_window_s = fps_window_s
        self._captured_at = captured_at  # looks up a frame's capture time, if the source knows
        self._latest: LatestFrame | None = None
        self._arrivals: deque[float] = deque()
        self._frames_total = 0
        self._task: asyncio.Task[None] | None = None

    @property
    def latest(self) -> LatestFrame | None:
        return self._latest

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="latest-frame-grabber")

    async def stop(self) -> None:
        self._track.stop()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    def stats(self) -> StreamStats:
        now = time.monotonic()
        self._trim(now)
        fps = len(self._arrivals) / self._fps_window_s
        latest = self._latest
        return StreamStats(
            fps=round(fps, 1),
            width=latest.frame.width if latest else None,
            height=latest.frame.height if latest else None,
            frames_total=self._frames_total,
        )

    def _trim(self, now: float) -> None:
        while self._arrivals and now - self._arrivals[0] > self._fps_window_s:
            self._arrivals.popleft()

    async def _run(self) -> None:
        try:
            while True:
                frame = await self._track.recv()
                if not isinstance(frame, VideoFrame):
                    continue
                now = time.monotonic()
                captured = self._captured_at(frame) if self._captured_at else None
                self._latest = LatestFrame(frame, datetime.now(UTC), now, captured)
                self._frames_total += 1
                self._arrivals.append(now)
                self._trim(now)
        except MediaStreamError:
            logger.info("grabber: source track ended after %d frames", self._frames_total)
