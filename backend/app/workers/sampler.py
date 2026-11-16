"""Server-side keyframe sampling for the `server_only` strategy.

The phone only streams; SERVER_SAMPLE_FPS times per second this job takes the newest frame of
the live WebRTC track (kept in memory by the LatestFrameGrabber) and hands it to the SAME
pipeline the phone uploads go through — `FramePipeline.ingest` — which filters (quality +
near-duplicate), blurs faces and stores. Nothing is written here.

Detection is not done twice: the live privacy filter already finds faces and persons in every
picture, so the sampler prefers the newest picture the filter has analysed and passes its
boxes along (`FrameInput.detections`). The boxes and the image come from the same frame object.
If the filter has no result (or lags behind), the newest frame is sent without boxes and the
pipeline detects by itself.

One frame at a time: the next sample waits for the previous one to finish, and a full analysis
queue just skips a sample. The live stream is never slowed down — the frame is copied to a BGR
array in a worker thread with this job's own scaler (see the warning in streaming/grabber.py).
"""

import asyncio
import contextlib
import logging
from typing import Protocol
from uuid import UUID

import numpy as np
from av import VideoFrame
from av.video.reformatter import VideoReformatter

from app.processing.faces import FrameDetections
from app.processing.pipeline import FrameInput, FramePipeline, IngestResult
from app.streaming.grabber import LatestFrame
from app.workers.analysis import QueueFullError

logger = logging.getLogger(__name__)

# A picture analysed by the live filter is used while it is at most this much older than the
# newest picture; beyond that the filter is lagging and the newest picture is sampled directly.
MAX_DETECTED_LAG_S = 1.5


class FrameSource(Protocol):
    """The part of StreamManager the sampler needs."""

    @property
    def publisher_session_id(self) -> UUID | None: ...
    def latest_frame(self) -> LatestFrame | None: ...
    def latest_detected_frame(self) -> tuple[LatestFrame, FrameDetections] | None: ...


def frame_to_bgr(frame: VideoFrame, reformatter: VideoReformatter) -> np.ndarray:
    """Copy a (shared) video frame into a new BGR array. Never `frame.reformat()`: that would
    use the swscale context cached on the shared frame object."""
    return reformatter.reformat(frame, format="bgr24").to_ndarray()


class ServerSampler:
    def __init__(
        self, source: FrameSource, pipeline: FramePipeline, strategy: str, sample_fps: float
    ) -> None:
        self._source = source
        self._pipeline = pipeline
        self._strategy = strategy
        self._interval_s = 1.0 / sample_fps
        self._reformatter = VideoReformatter()  # own scaler, used from one thread at a time
        self._last_sampled: float | None = None
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="server-sampler")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def sample_once(self) -> IngestResult | None:
        """Process the newest live frame, unless there is none or it was already sampled."""
        session_id = self._source.publisher_session_id
        latest = self._source.latest_frame()
        if session_id is None or latest is None:
            return None
        detections: FrameDetections | None = None
        detected = self._source.latest_detected_frame()
        if detected is not None:
            analysed, found = detected
            if latest.received_monotonic - analysed.received_monotonic <= MAX_DETECTED_LAG_S:
                latest, detections = analysed, found  # same frame object as the boxes
        if latest.received_monotonic == self._last_sampled:
            return None  # the stream has not produced a new frame since the last sample
        self._last_sampled = latest.received_monotonic
        image = await asyncio.to_thread(frame_to_bgr, latest.frame, self._reformatter)
        try:
            return await self._pipeline.ingest(
                FrameInput(
                    session_id=session_id,
                    strategy=self._strategy,
                    source="server",
                    captured_at=latest.capture_time,
                    image=image,
                    dedupe=True,
                    detections=detections,
                )
            )
        except QueueFullError:
            return None  # analysis is behind: skip this sample

    async def _loop(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            started = loop.time()
            try:
                await self.sample_once()
            except Exception:  # database/storage hiccup: keep sampling
                logger.exception("server sampling failed; continuing")
            await asyncio.sleep(max(0.0, self._interval_s - (loop.time() - started)))
