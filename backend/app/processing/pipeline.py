"""The keyframe pipeline — the ONLY code path that writes an image to object storage.

Phone uploads (`POST /api/frames`) and server-side sampling (`server_only`) both call
`FramePipeline.ingest`. The order is fixed by CLAUDE.md rule 3 and must not be rearranged:

    1. analyse the ORIGINAL frame in memory (decode, quality; later: YOLO objects, OCR, CLIP)
    2. detect faces (YuNet) and persons (YOLO), blur faces + backup head areas
    3. write ONLY the blurred image and the thumbnail made from it      <- `_store`
    4. discard the original (it only ever existed in this function's memory)

If a detector is missing or raises — or anything else fails before step 3 — the frame is
dropped and nothing is written. There is no fallback that stores an unblurred image.

Steps 1-2 run on the bounded analysis queue (worker threads); the event loop only awaits.
Every step is timed into `pipeline_events` for the strategy comparison.
"""

import asyncio
import contextlib
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol
from uuid import UUID

import cv2
import numpy as np

from app.core.config import Settings
from app.core.events import EventBus
from app.database.repositories.frames import NewEvent, NewFrame
from app.processing.faces import blur_faces
from app.processing.loader import Detectors
from app.processing.quality import Quality, assess, hamming
from app.workers.analysis import AnalysisQueue

logger = logging.getLogger(__name__)

Source = Literal["phone", "server"]
JPEG = "image/jpeg"


class FrameStorage(Protocol):
    bucket: str

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...
    def delete_keys(self, keys: list[str]) -> None: ...


class FrameSink(Protocol):
    async def save(self, frame: NewFrame | None, events: list[NewEvent]) -> None: ...


@dataclass(frozen=True, slots=True)
class FrameInput:
    """One candidate frame. Exactly one of `jpeg` / `image` is set."""

    session_id: UUID
    strategy: str
    source: Source
    captured_at: datetime
    jpeg: bytes | None = None  # phone upload (full-resolution JPEG)
    image: np.ndarray | None = None  # server sampling: BGR array, already in memory
    dedupe: bool = False  # server sampling: drop near-duplicates of the last stored frame
    client: dict[str, Any] | None = None  # phone-side scores and filter counters


@dataclass(frozen=True, slots=True)
class StoredFrame:
    id: UUID
    session_id: UUID
    source: Source
    captured_at: datetime
    width: int
    height: int
    size_bytes: int
    blur_score: float
    brightness: float
    faces_blurred: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class IngestResult:
    stored: bool
    reason: str | None  # why it was rejected (None when stored)
    frame: StoredFrame | None
    timings_ms: dict[str, float]


@dataclass(slots=True)
class _Step:
    step: str
    duration_ms: float
    kept: bool = True
    bytes: int | None = None
    detail: dict[str, Any] | None = None


@dataclass(slots=True)
class _Analysis:
    """Result of the CPU part. `reason` set = rejected, and no image data is carried."""

    steps: list[_Step] = field(default_factory=list)
    reason: str | None = None
    jpeg: bytes = b""  # BLURRED image
    thumb: bytes = b""  # thumbnail of the BLURRED image
    width: int = 0
    height: int = 0
    quality: Quality | None = None
    faces_blurred: int = 0


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


class FramePipeline:
    def __init__(
        self,
        settings: Settings,
        detectors: Detectors,
        storage: FrameStorage,
        sink: FrameSink,
        bus: EventBus,
        queue: AnalysisQueue,
    ) -> None:
        self._settings = settings
        self._detectors = detectors
        self._storage = storage
        self._sink = sink
        self._bus = bus
        self._queue = queue
        self._last_phash: dict[UUID, int] = {}  # per session, for server-side dedupe

    @property
    def queue_depth(self) -> int:
        return self._queue.depth

    # ------------------------------------------------------------------ entry point

    async def ingest(self, inp: FrameInput) -> IngestResult:
        """Analyse, blur and store one frame. Raises `QueueFullError` when the analysis queue
        is full; every other failure before storage is a rejection, not an exception."""
        started = time.perf_counter()
        analysis = await self._queue.run(self._analyze, inp)

        if analysis.reason is not None:
            await self._sink.save(None, self._events(inp, analysis, None, _ms(started)))
            self._bus.publish(
                "frame.rejected",
                session_id=str(inp.session_id),
                source=inp.source,
                reason=analysis.reason,
            )
            return IngestResult(False, analysis.reason, None, self._timings(analysis))

        assert analysis.quality is not None
        frame_id = uuid.uuid4()
        object_key = f"frames/{inp.session_id}/{frame_id}.jpg"
        thumb_key = f"thumbs/{inp.session_id}/{frame_id}.jpg"
        expires_at = datetime.now(UTC) + timedelta(minutes=self._settings.frame_retention_minutes)

        store_start = time.perf_counter()
        await asyncio.to_thread(self._store, object_key, analysis.jpeg, thumb_key, analysis.thumb)
        analysis.steps.append(
            _Step("store", _ms(store_start), bytes=len(analysis.jpeg) + len(analysis.thumb))
        )

        record = NewFrame(
            id=frame_id,
            session_id=inp.session_id,
            source=inp.source,
            captured_at=inp.captured_at,
            bucket=self._storage.bucket,
            object_key=object_key,
            thumb_key=thumb_key,
            width=analysis.width,
            height=analysis.height,
            size_bytes=len(analysis.jpeg),
            blur_score=analysis.quality.blur_score,
            brightness=analysis.quality.brightness,
            phash=analysis.quality.phash_hex,
            faces_blurred=analysis.faces_blurred,
            expires_at=expires_at,
        )
        try:
            await self._sink.save(record, self._events(inp, analysis, frame_id, _ms(started)))
        except BaseException:
            # No database row = nothing would ever expire these objects: remove them now.
            with contextlib.suppress(Exception):
                await asyncio.to_thread(self._storage.delete_keys, [object_key, thumb_key])
            raise

        self._last_phash[inp.session_id] = analysis.quality.phash
        stored = StoredFrame(
            id=frame_id,
            session_id=inp.session_id,
            source=inp.source,
            captured_at=inp.captured_at,
            width=analysis.width,
            height=analysis.height,
            size_bytes=len(analysis.jpeg),
            blur_score=analysis.quality.blur_score,
            brightness=analysis.quality.brightness,
            faces_blurred=analysis.faces_blurred,
            expires_at=expires_at,
        )
        self._bus.publish(
            "frame.stored",
            frame_id=str(frame_id),
            session_id=str(inp.session_id),
            source=inp.source,
            captured_at=inp.captured_at.isoformat(),
            expires_at=expires_at.isoformat(),
            width=stored.width,
            height=stored.height,
            faces_blurred=stored.faces_blurred,
        )
        return IngestResult(True, None, stored, self._timings(analysis))

    # ------------------------------------------------------------------ storage (rule 3)

    def _store(self, object_key: str, jpeg: bytes, thumb_key: str, thumb: bytes) -> None:
        """THE ONLY PLACE that writes images to object storage. Its arguments come from
        `_analyze`, which returns image bytes only after the blur step has succeeded."""
        self._storage.put_bytes(object_key, jpeg, JPEG)
        self._storage.put_bytes(thumb_key, thumb, JPEG)

    # ------------------------------------------------------------------ CPU part (worker thread)

    def _analyze(self, inp: FrameInput) -> _Analysis:
        out = _Analysis()
        try:
            self._analyze_into(inp, out)
        except Exception:
            # Anything unexpected: drop the frame. Never fall through to storage.
            logger.exception("pipeline failed; frame dropped (session=%s)", inp.session_id)
            out.reason = out.reason or "pipeline_error"
        if out.reason is not None:
            out.jpeg = out.thumb = b""  # a rejected frame carries no image data
        return out

    def _analyze_into(self, inp: FrameInput, out: _Analysis) -> None:
        settings = self._settings

        # 1. the original frame, in memory only
        if inp.jpeg is not None:
            start = time.perf_counter()
            image = cv2.imdecode(np.frombuffer(inp.jpeg, np.uint8), cv2.IMREAD_COLOR)
            ok = image is not None and image.size > 0
            out.steps.append(_Step("decode", _ms(start), kept=ok, bytes=len(inp.jpeg)))
            if not ok:
                out.reason = "invalid_image"
                return
        elif inp.image is not None:
            image = inp.image
        else:
            raise ValueError("FrameInput needs jpeg or image")
        out.height, out.width = image.shape[:2]

        start = time.perf_counter()
        out.quality = assess(image, settings.thresholds)
        reason = out.quality.reason
        last = self._last_phash.get(inp.session_id)
        if (
            reason is None
            and inp.dedupe
            and last is not None
            and hamming(out.quality.phash, last) < settings.thresholds.phash_min_hamming_distance
        ):
            reason = "duplicate"
        out.steps.append(
            _Step(
                "quality",
                _ms(start),
                kept=reason is None,
                detail={
                    "blur_score": round(out.quality.blur_score, 1),
                    "brightness": round(out.quality.brightness, 1),
                },
            )
        )
        if reason is not None:
            out.reason = reason
            return

        # 2. faces + persons, then blur. No detector, or a detector error = no storage.
        faces_detector, persons_detector = self._detectors.faces, self._detectors.persons
        if faces_detector is None or persons_detector is None:
            out.reason = "detectors_unavailable"
            return

        start = time.perf_counter()
        try:
            faces = faces_detector.detect(image)
        except Exception:
            logger.exception("face detection failed; frame dropped")
            out.steps.append(_Step("faces", _ms(start), kept=False))
            out.reason = "face_detection_failed"
            return
        out.steps.append(_Step("faces", _ms(start), detail={"faces": len(faces)}))

        start = time.perf_counter()
        try:
            persons = [d.box for d in persons_detector.detect(image, labels=["person"])]
        except Exception:
            logger.exception("person detection failed; frame dropped")
            out.steps.append(_Step("persons", _ms(start), kept=False))
            out.reason = "person_detection_failed"
            return
        out.steps.append(_Step("persons", _ms(start), detail={"persons": len(persons)}))

        start = time.perf_counter()
        blurred, out.faces_blurred = blur_faces(
            image,
            faces,
            persons,
            padding=settings.face_box_padding,
            head_fraction=settings.person_head_fraction,
            strength=settings.face_blur_strength,
        )
        out.steps.append(_Step("blur", _ms(start), detail={"regions": out.faces_blurred}))
        del image  # 4. the original is not used past this point

        # 3. encode the BLURRED image; the thumbnail is made from the blurred image too
        start = time.perf_counter()
        params = [cv2.IMWRITE_JPEG_QUALITY, settings.frame_jpeg_quality]
        scale = settings.thumbnail_px / max(out.width, out.height)
        thumb_image = blurred
        if scale < 1.0:
            size = (max(1, round(out.width * scale)), max(1, round(out.height * scale)))
            thumb_image = cv2.resize(blurred, size, interpolation=cv2.INTER_AREA)
        ok_full, full = cv2.imencode(".jpg", blurred, params)
        ok_thumb, thumb = cv2.imencode(".jpg", thumb_image, params)
        if not (ok_full and ok_thumb):
            out.steps.append(_Step("encode", _ms(start), kept=False))
            out.reason = "encode_failed"
            return
        out.jpeg, out.thumb = full.tobytes(), thumb.tobytes()
        out.steps.append(_Step("encode", _ms(start), bytes=len(out.jpeg)))

    # ------------------------------------------------------------------ events

    @staticmethod
    def _timings(analysis: _Analysis) -> dict[str, float]:
        return {step.step: step.duration_ms for step in analysis.steps}

    def _events(
        self, inp: FrameInput, analysis: _Analysis, frame_id: UUID | None, total_ms: float
    ) -> list[NewEvent]:
        def event(step: str, kept: bool, **kwargs: Any) -> NewEvent:
            return NewEvent(
                session_id=inp.session_id,
                step=step,
                strategy=inp.strategy,
                kept=kept,
                frame_id=frame_id,
                **kwargs,
            )

        events = []
        if inp.client is not None:  # what the phone measured before uploading
            events.append(event("phone_filter", True, detail=inp.client))
        events += [
            event(s.step, s.kept, bytes=s.bytes, duration_ms=s.duration_ms, detail=s.detail)
            for s in analysis.steps
        ]
        events.append(
            event(
                "total",
                analysis.reason is None,
                bytes=len(inp.jpeg) if inp.jpeg is not None else None,  # bytes sent by the phone
                duration_ms=total_ms,
                detail={"source": inp.source, "reason": analysis.reason},
            )
        )
        return events
