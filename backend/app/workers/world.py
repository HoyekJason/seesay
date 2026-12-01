"""Keyframe worker for YOLO-World (0.13.0): doors, stairs, paper, signs and poles.

The storage pipeline hands every stored keyframe (about one a second) to `WorldQueue.submit`.
The queue holds ONE frame: a newer keyframe replaces one still waiting (`world_skipped`
recorded for the replaced frame). One worker thread runs the detector on the stored,
face-blurred JPEG — never on the live pictures, so the live filter is not slowed by it.

Results:
- the labels are stored in `detected_objects` with `source = 'world'` (search finds them);
- door, stairs and pole go through their own obstacle monitor (Part 1's rules: size + middle
  third, approaching, cooldown); a warning says it comes from a keyframe and how old that
  keyframe is, and is not sent when it is older than WORLD_WARNING_MAX_AGE_S (4 s: on the office
  CPU a keyframe is 2.5-3.5 s old by the time it has been stored and analysed);
- a `world` step with its duration goes to `pipeline_events` (busy time per second).

A failure is recorded and the frame stays stored without these labels.

The detector runs in its own one-thread process (processing/world_process.py) so it uses an
idle core instead of the live filter's threads. While a question is being answered the worker
is paused (`pause` / `resume`, counted like the OCR pause): keyframes keep replacing the waiting
one and the newest is analysed afterwards.
"""

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

import cv2
import numpy as np

from app.core.events import EventBus
from app.database.repositories.frames import NewEvent
from app.processing.faces import Detection, FrameDetections
from app.streaming.obstacles import ObstacleMonitor

logger = logging.getLogger(__name__)


class Detector(Protocol):
    def detect(self, image_bgr: np.ndarray) -> list[Detection]: ...


class WorldSink(Protocol):
    async def save_world(
        self, frame_id: UUID, detections: list[Detection], events: list[NewEvent]
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class WorldJob:
    frame_id: UUID
    session_id: UUID
    stored_jpeg: bytes  # the stored, face-blurred picture
    captured_at: datetime  # on the server's clock


class WorldQueue:
    def __init__(
        self,
        detector: Detector,
        sink: WorldSink,
        bus: EventBus,
        monitor: ObstacleMonitor,
        max_warning_age_s: float = 4.0,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._detector = detector
        self._sink = sink
        self._bus = bus
        self.monitor = monitor
        self._max_age = max_warning_age_s
        self._clock = clock
        self._waiting: WorldJob | None = None
        self._wake = asyncio.Event()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="world")
        self._task: asyncio.Task[None] | None = None
        self.skipped = 0
        self.busy_ms_total = 0.0
        self._pauses = 0
        self._resumed = asyncio.Event()
        self._resumed.set()
        # Forwards a warning to the phone (set by the app: PhoneSettingsHub.notify).
        self.on_obstacle: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        # The live warnings' recent list (StreamManager.obstacles.recent), shared.
        self.recent: deque[dict[str, Any]] | None = None

    @property
    def depth(self) -> int:
        return 1 if self._waiting is not None else 0

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="world")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._executor.shutdown(wait=False, cancel_futures=True)
        close = getattr(self._detector, "close", None)
        if close is not None:  # the YOLO-World process
            await asyncio.to_thread(close)

    @property
    def paused(self) -> bool:
        return self._pauses > 0

    def pause(self) -> None:
        """A question is being answered: no detection until `resume` (calls are counted)."""
        self._pauses += 1
        self._resumed.clear()

    def resume(self) -> None:
        self._pauses = max(0, self._pauses - 1)
        if not self._pauses:
            self._resumed.set()

    def submit(self, job: WorldJob) -> None:
        """Queue of one: the newest keyframe replaces a waiting one."""
        replaced, self._waiting = self._waiting, job
        if replaced is not None:
            self.skipped += 1
            self._spawn_save(
                replaced.frame_id,
                [],
                [NewEvent(replaced.session_id, "world_skipped", False, replaced.frame_id)],
            )
        self._wake.set()

    def _spawn_save(self, frame_id: UUID, found: list[Detection], events: list[NewEvent]) -> None:
        task = asyncio.create_task(self._sink.save_world(frame_id, found, events))
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    async def _loop(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            await self._resumed.wait()  # paused while a question is answered
            job, self._waiting = self._waiting, None
            if job is None:
                continue
            try:
                await self.process(job)
            except Exception:  # never stop the worker
                logger.exception("world worker failed on frame %s", job.frame_id)

    async def process(self, job: WorldJob) -> list[Detection]:
        loop = asyncio.get_running_loop()
        start = time.perf_counter()
        try:
            found, size = await loop.run_in_executor(self._executor, self._detect, job.stored_jpeg)
        except Exception as exc:
            ms = (time.perf_counter() - start) * 1000
            self.busy_ms_total += ms
            await self._sink.save_world(
                job.frame_id,
                [],
                [
                    NewEvent(
                        job.session_id,
                        "world",
                        False,
                        job.frame_id,
                        duration_ms=round(ms, 2),
                        detail={"error": type(exc).__name__},
                    )
                ],
            )
            return []
        ms = (time.perf_counter() - start) * 1000
        self.busy_ms_total += ms
        labels = sorted({d.label for d in found})
        await self._sink.save_world(
            job.frame_id,
            found,
            [
                NewEvent(
                    job.session_id,
                    "world",
                    True,
                    job.frame_id,
                    duration_ms=round(ms, 2),
                    detail={"labels": labels, "found": len(found)},
                )
            ],
        )
        self._bus.publish("frame.world", frame_id=str(job.frame_id), labels=labels, ms=round(ms))
        self.warn(job, found, size)
        return found

    def _detect(self, jpeg: bytes) -> tuple[list[Detection], tuple[int, int]]:
        detect_jpeg = getattr(self._detector, "detect_jpeg", None)
        if detect_jpeg is not None:  # the one-thread process decodes the JPEG itself
            return detect_jpeg(jpeg)
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("stored JPEG cannot be decoded")
        height, width = image.shape[:2]
        return self._detector.detect(image), (width, height)

    def warn(
        self, job: WorldJob, found: list[Detection], size: tuple[int, int]
    ) -> list[dict[str, Any]]:
        """Door / stairs / pole warnings from this keyframe; none when it is too old."""
        width, height = size
        age_s = max(0.0, (self._clock() - job.captured_at).total_seconds())
        warnings = self.monitor.observe(
            FrameDetections(faces=(), persons=(), width=width, height=height, objects=tuple(found))
        )
        sent = []
        for warning in warnings:
            if age_s > self._max_age:
                logger.info("keyframe warning %s dropped: %.1f s old", warning.label, age_s)
                continue
            payload = {
                "session_id": str(job.session_id),
                "source": "keyframe",
                "age_s": round(age_s, 2),
                **warning.event(),
            }
            event = self._bus.publish("obstacle.warning", **payload)
            sent.append(dict(event))
            if self.recent is not None:
                self.recent.appendleft(dict(event))  # the dashboard's recent warnings
            if self.on_obstacle is not None:
                task = asyncio.create_task(
                    self.on_obstacle({"type": "obstacle.warning", **payload})
                )
                task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
        return sent
