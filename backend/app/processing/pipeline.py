"""The keyframe pipeline, stage 1 — the ONLY code path that writes an image to object storage.

Server-side sampling of the live stream (workers/sampler.py) calls `FramePipeline.ingest`;
nothing else stores a frame. The order is fixed by CLAUDE.md rule 3 and must not be rearranged:

    1. the ORIGINAL frame in memory: quality and duplicate check
    2. faces (YuNet) and objects (YOLO, one inference, all classes) on the original picture.
       If the live privacy filter already detected them in this exact picture
       (`FrameInput.detections`), those boxes are reused and the detectors are not run again;
       otherwise the pipeline detects by itself. One of the two always happens.
    3. enhancement when the frame is in the recoverable band (CLAHE when dark, unsharp mask
       when soft). It does not move pixels, so the boxes stay valid.
    4. blur faces + backup head areas on the enhanced picture. Keeper exception (0.10.0,
       processing/keeper.py): when it is on, a face recognised on the ORIGINAL picture as the
       enrolled keeper (very confident match only) is left unblurred; every other face is
       blurred as before
    5. re-check: decode the exact JPEG that will be stored, search it again at the lower
       FACE_RECHECK_THRESHOLD, blur anything found and re-encode (at most 2 rounds); a frame
       that still shows a face is dropped (`face_recheck_failed`). Same keeper rule: a face
       found here is left only if it is recognised as the keeper in that final image
    6. write ONLY that final image and the thumbnail made from it        <- `_store`
       plus the frame row and its object labels
    7. discard the original. The enhanced UNBLURRED picture is handed to the enrichment queue
       (stage 2, workers/enrichment.py) for OCR — in memory only, never written.

If a detector is missing or raises — or anything else fails before step 6 — the frame is
dropped and nothing is written. There is no fallback that stores an unblurred image.

Steps 1-5 run on the bounded analysis queue (worker threads); the event loop only awaits.
Every step is timed into `pipeline_events` for the performance measurements.
"""

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol
from uuid import UUID

import cv2
import numpy as np

from app.core.config import Settings
from app.core.events import EventBus
from app.database.repositories.frames import NewEvent, NewFrame
from app.processing.enhance import enhance
from app.processing.faces import (
    Box,
    Detection,
    FrameDetections,
    blur_faces,
    blur_region,
    describe_regions,
)
from app.processing.keeper import KeeperGate, Split
from app.processing.loader import Detectors
from app.processing.quality import Quality, assess, hamming
from app.workers.analysis import AnalysisQueue
from app.workers.enrichment import EnrichmentJob
from app.workers.world import WorldJob

logger = logging.getLogger(__name__)

Source = Literal["server"]
JPEG = "image/jpeg"


class WorldSubmitter(Protocol):
    def submit(self, job: WorldJob) -> None: ...


class FrameStorage(Protocol):
    bucket: str

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...
    def delete_keys(self, keys: list[str]) -> None: ...


class FrameSink(Protocol):
    async def save(
        self, frame: NewFrame | None, events: list[NewEvent], objects: Sequence[Detection] = ()
    ) -> None: ...


class Enricher(Protocol):
    """Stage 2 (workers/enrichment.py): takes a stored frame; never blocks."""

    def submit(self, job: EnrichmentJob) -> None: ...


@dataclass(frozen=True, slots=True)
class FrameInput:
    """One candidate frame. Exactly one of `jpeg` / `image` is set."""

    session_id: UUID
    captured_at: datetime
    jpeg: bytes | None = None  # an encoded picture (tests, tools)
    image: np.ndarray | None = None  # server sampling: BGR array, already in memory
    dedupe: bool = False  # drop near-duplicates of the last stored frame
    source: Source = "server"
    # Boxes the live privacy filter found in THIS picture (same frame object). When set and
    # the size matches, the pipeline reuses them instead of detecting again.
    detections: FrameDetections | None = None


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
    enhanced: bool = False
    objects: tuple[Detection, ...] = ()
    keeper_visible: bool = False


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
    enhanced: bool = False
    objects: list[Detection] = field(default_factory=list)  # to store with the frame
    # Keeper faces left unblurred in the stored image (padded boxes), 0.10.0. A vision model
    # gets the stored image with these blurred too.
    keeper_boxes: list[list[int]] = field(default_factory=list)
    # Enhanced UNBLURRED picture, for OCR in the enrichment stage. Memory only.
    ocr_image: np.ndarray | None = None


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
        enricher: Enricher | None = None,
        keeper: KeeperGate | None = None,
        world: WorldSubmitter | None = None,
    ) -> None:
        self._settings = settings
        self._keeper = keeper  # None: everyone is blurred (no keeper exception)
        self._world = world  # YOLO-World on stored keyframes (0.13.0); None: not run
        self._detectors = detectors
        self._storage = storage
        self._sink = sink
        self._bus = bus
        self._queue = queue
        self._enricher = enricher  # None: frames are stored without text and embedding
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
            enhanced=analysis.enhanced,
            informative=bool(analysis.objects),  # the enrichment adds "or has text"
            keeper_visible=bool(analysis.keeper_boxes),
            keeper_boxes=analysis.keeper_boxes or None,
        )
        ocr_image, analysis.ocr_image = analysis.ocr_image, None
        try:
            await self._sink.save(
                record, self._events(inp, analysis, frame_id, _ms(started)), analysis.objects
            )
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
            enhanced=analysis.enhanced,
            objects=tuple(analysis.objects),
            keeper_visible=bool(analysis.keeper_boxes),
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
            enhanced=stored.enhanced,
            objects=sorted({found.label for found in stored.objects}),
            keeper_visible=stored.keeper_visible,
        )
        # Stage 2: text and embedding, on the enrichment worker. The unblurred picture goes
        # only into that in-memory queue.
        if self._enricher is not None:
            self._enricher.submit(
                EnrichmentJob(
                    frame_id=frame_id,
                    session_id=inp.session_id,
                    image=ocr_image,
                    stored_jpeg=analysis.jpeg,
                    object_count=len(analysis.objects),
                    stored_monotonic=time.monotonic(),
                    phash=analysis.quality.phash,
                    object_labels=frozenset(found.label for found in analysis.objects),
                )
            )
        del ocr_image
        # YOLO-World (0.13.0): the stored, face-blurred JPEG, on its own worker (queue of 1).
        if self._world is not None:
            self._world.submit(
                WorldJob(
                    frame_id=frame_id,
                    session_id=inp.session_id,
                    stored_jpeg=analysis.jpeg,
                    captured_at=inp.captured_at,
                )
            )
        return IngestResult(True, None, stored, self._timings(analysis))

    # ------------------------------------------------------------------ storage (rule 3)

    def _store(self, object_key: str, jpeg: bytes, thumb_key: str, thumb: bytes) -> None:
        """THE ONLY PLACE that writes images to object storage. Its arguments come from
        `_analyze`, which returns image bytes only after the blur and the re-check have
        succeeded."""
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
            out.ocr_image = None
            out.objects = []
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

        # 2. faces + persons, then blur. Boxes come either from the live privacy filter (same
        #    picture) or from this pipeline's own detectors — never from neither.
        faces_detector, persons_detector = self._detectors.faces, self._detectors.persons
        recheck_detector = self._detectors.recheck
        if recheck_detector is None:  # the stored JPEG is always re-checked
            out.reason = "detectors_unavailable"
            return

        reused = inp.detections
        if reused is not None and (reused.width, reused.height) != (out.width, out.height):
            reused = None  # not this picture's size: do not trust the boxes
        if reused is not None:
            faces, persons = list(reused.faces), list(reused.persons)
            objects = list(reused.objects)
            out.steps.append(
                _Step(
                    "reuse",
                    0.0,
                    detail={"faces": len(faces), "persons": len(persons), "objects": len(objects)},
                )
            )
        else:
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
                objects = persons_detector.detect(image)  # one inference, all classes
                persons = [d.box for d in objects if d.label == "person"]
            except Exception:
                logger.exception("person detection failed; frame dropped")
                out.steps.append(_Step("persons", _ms(start), kept=False))
                out.reason = "person_detection_failed"
                return
            out.steps.append(
                _Step(
                    "persons", _ms(start), detail={"persons": len(persons), "objects": len(objects)}
                )
            )

        # Keeper exception: decided on the ORIGINAL picture, by this pipeline itself (the live
        # filter's decision is not reused). Off, no keeper or any doubt: every face is blurred.
        split = self._split(image, faces)
        faces = list(split.others)
        keep = split.keeper_faces

        # Objects to store: persons at the detector's own threshold (they drive the head blur),
        # every other class from OBJECT_STORE_CONFIDENCE up.
        out.objects = [
            found
            for found in objects
            if found.label == "person" or found.confidence >= settings.object_store_confidence
        ]

        # 3. enhancement in the recoverable band. Pixels do not move: the boxes stay valid.
        if out.quality.needs_clahe or out.quality.needs_sharpen:
            start = time.perf_counter()
            used_clahe, used_sharpen = out.quality.needs_clahe, out.quality.needs_sharpen
            image = enhance(image, clahe=used_clahe, sharpen=used_sharpen)
            after = assess(image, settings.thresholds)
            if used_clahe and not used_sharpen:
                # A dark frame's sharpness can only be judged once it has been brightened.
                if after.blur_score < settings.thresholds.blur_reject_below:
                    out.steps.append(
                        _Step(
                            "enhance",
                            _ms(start),
                            kept=False,
                            detail={"clahe": True, "blur_after": round(after.blur_score, 1)},
                        )
                    )
                    out.reason = "blurry"
                    return
                if after.blur_score <= settings.thresholds.blur_min_laplacian_var:
                    used_sharpen = True
                    image = enhance(image, clahe=False, sharpen=True)
                    after = assess(image, settings.thresholds)
            out.enhanced = True
            out.steps.append(
                _Step(
                    "enhance",
                    _ms(start),
                    detail={
                        "clahe": used_clahe,
                        "sharpen": used_sharpen,
                        "blur_before": round(out.quality.blur_score, 1),
                        "blur_after": round(after.blur_score, 1),
                        "brightness_before": round(out.quality.brightness, 1),
                        "brightness_after": round(after.brightness, 1),
                    },
                )
            )
        # The (possibly enhanced) unblurred picture: for OCR in stage 2, in memory only.
        out.ocr_image = image

        # 4. blur
        start = time.perf_counter()
        blurred, out.faces_blurred = blur_faces(
            image,
            faces,
            persons,
            padding=settings.face_box_padding,
            head_fraction=settings.person_head_fraction,
            strength=settings.face_blur_strength,
            head_rule=settings.head_rule,
            keep=keep,
        )
        regions, skipped = describe_regions(
            faces,
            persons,
            padding=settings.face_box_padding,
            head_fraction=settings.person_head_fraction,
            size=(out.width, out.height),
            rule=settings.head_rule,
            keep=keep,
        )
        for item, match in zip(skipped, split.keeper, strict=False):  # keeper items come first
            item["keeper_matches"], item["keeper_best"] = match.matches, match.best
        out.steps.append(
            _Step(
                "blur",
                _ms(start),
                detail={
                    "regions": out.faces_blurred,
                    "boxes_from": "live_filter" if reused is not None else "pipeline",
                    "image": [out.width, out.height],
                    # which detector caused each region: face (YuNet score) or the head area of
                    # a person box without a face (YOLO confidence)
                    "items": regions,
                    # person boxes whose head-area backup was skipped (hand at the frame's edge)
                    "skipped": skipped,
                },
            )
        )
        del image  # only `out.ocr_image` still refers to the unblurred picture

        # 5. encode the BLURRED image, then re-check the exact bytes that would be stored
        start = time.perf_counter()
        params = [cv2.IMWRITE_JPEG_QUALITY, settings.frame_jpeg_quality]
        ok, encoded = cv2.imencode(".jpg", blurred, params)
        if not ok:
            out.steps.append(_Step("encode", _ms(start), kept=False))
            out.reason = "encode_failed"
            return
        jpeg = encoded.tobytes()
        encode_step = _Step("encode", _ms(start))
        out.steps.append(encode_step)
        del blurred

        start = time.perf_counter()
        rounds = regions_added = 0
        recheck_items: list[dict] = []
        recheck_blurred: list[Box] = []
        try:
            while True:
                # What a viewer of the stored file would see: the decoded JPEG, not the array
                # it was encoded from (compression shifts detector scores).
                final = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                if final is None:
                    raise ValueError("stored JPEG cannot be decoded")
                found = recheck_detector.detect(final)
                # Same keeper rule on the final image: only a face recognised as the keeper
                # in THESE bytes may stay; everything else is blurred or drops the frame.
                recheck_split = self._split(final, found)
                remaining = list(recheck_split.others)
                if not remaining or rounds >= settings.face_recheck_max_rounds:
                    break
                rounds += 1
                recheck_items += [
                    {
                        "source": "recheck",
                        "round": rounds,
                        "score": box.score,
                        "face_box": [box.x, box.y, box.w, box.h],
                    }
                    for box in remaining
                ]
                recheck_blurred += remaining
                regions_added += sum(
                    blur_region(
                        final, box.padded(settings.face_box_padding), settings.face_blur_strength
                    )
                    for box in remaining
                )
                ok, encoded = cv2.imencode(".jpg", final, params)
                if not ok:
                    raise ValueError("re-encode failed")
                jpeg = encoded.tobytes()
        except Exception:
            logger.exception("face re-check failed; frame dropped")
            out.steps.append(_Step("recheck", _ms(start), kept=False))
            out.reason = "face_recheck_failed"
            return
        detail = {"rounds": rounds, "regions_added": regions_added, "items": recheck_items}
        if remaining:  # still a face after the last allowed round: never store it
            detail["remaining"] = len(remaining)
            out.steps.append(_Step("recheck", _ms(start), kept=False, detail=detail))
            out.reason = "face_recheck_failed"
            return
        out.steps.append(_Step("recheck", _ms(start), detail=detail))
        out.faces_blurred += regions_added
        # Keeper faces still unblurred in the stored image: those step 4 kept, minus any the
        # re-check blurred. Recorded (padded) so a vision model gets them blurred too.
        pad = settings.face_box_padding
        out.keeper_boxes = [
            [b.x, b.y, b.w, b.h]
            for b in (
                face.padded(pad)
                for face in keep
                if all(face.iou(done) < 0.3 for done in recheck_blurred)
            )
        ]

        # The thumbnail is made from the FINAL image (after the re-check).
        start = time.perf_counter()
        scale = settings.thumbnail_px / max(out.width, out.height)
        thumb_image = final
        if scale < 1.0:
            size = (max(1, round(out.width * scale)), max(1, round(out.height * scale)))
            thumb_image = cv2.resize(final, size, interpolation=cv2.INTER_AREA)
        ok, thumb = cv2.imencode(".jpg", thumb_image, params)
        if not ok:
            encode_step.kept = False
            out.reason = "encode_failed"
            return
        encode_step.duration_ms = round(encode_step.duration_ms + _ms(start), 2)  # image + thumb
        encode_step.bytes = len(jpeg)
        out.jpeg, out.thumb = jpeg, thumb.tobytes()

    def _split(self, image: np.ndarray, faces: Sequence[Box]) -> Split:
        if self._keeper is None:
            return Split((), tuple(faces))
        return self._keeper.split(image, faces)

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
                kept=kept,
                frame_id=frame_id,
                **kwargs,
            )

        events = [
            event(s.step, s.kept, bytes=s.bytes, duration_ms=s.duration_ms, detail=s.detail)
            for s in analysis.steps
        ]
        events.append(
            event(
                "total",
                analysis.reason is None,
                bytes=len(inp.jpeg) if inp.jpeg is not None else None,
                duration_ms=total_ms,
                detail={"source": inp.source, "reason": analysis.reason},
            )
        )
        return events
