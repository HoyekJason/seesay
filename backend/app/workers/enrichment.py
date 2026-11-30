"""Stage 2 — enrichment: text (OCR) and the embedding for a frame that is ALREADY stored.

Runs on its own worker thread, so slow text reading can never hold up the storage pipeline
or the live stream.

For each stored frame:
  1. OCR on the enhanced UNBLURRED picture. That picture exists only in this queue, in memory,
     and is released as soon as OCR finishes or the job is skipped. It is never written.
     OCR reads a copy with a long side of at most OCR_MAX_SIDE (960 px); the boxes are scaled
     back to the stored image. OCR runs only when the scene changed since the last frame of
     the session that was sent to OCR: perceptual-hash distance >= OCR_SCENE_MIN_HAMMING (16),
     or a different set of object labels, or OCR_MAX_INTERVAL_S (10 s) passed. This is decided
     when the frame ENTERS the queue: an unchanged frame releases its picture right away,
     `ocr_skipped_unchanged` is recorded and only the (fast) embedding waits in the queue. If
     the reference frame is then dropped from the queue or its OCR fails, the reference is
     cleared, so the next frame is read.
  2. Embedding from the STORED, face-blurred JPEG (the exact bytes that were written).
  3. `frames.informative` = has OCR text or at least one detected object; `frame.enriched` event.

The queue is small and bounded (ENRICHMENT_QUEUE_SIZE, 4). When it is full, the OLDEST waiting
job is dropped: its picture is released and `enrichment_skipped` is recorded for that frame —
recent frames matter more than old ones. If OCR or the embedding fails, the frame stays stored
without that data and the failed step is recorded; only face-detection failures drop a frame.

While a question is being answered (`pause()` ... `resume()`, nested calls counted), OCR is
skipped for the frames processed in that time — it is the biggest CPU user while streaming and
would slow speech-to-text and the answer. Those frames are still stored, blurred and embedded;
their picture is released unread and `ocr_skipped_question` is recorded. An OCR call already
running when the question arrives finishes (it cannot be interrupted).

Events written to `pipeline_events`: `ocr`, `ocr_skipped_unchanged`, `ocr_skipped_question`,
`embedding`, `enriched`
(duration = time from "frame stored" to "frame enriched", in ms) and `enrichment_skipped`.
"""

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

import numpy as np

from app.core.events import EventBus
from app.database.repositories.frames import NewEvent
from app.processing.ocr import TextBox, TextReader, read_downscaled
from app.processing.quality import hamming
from app.retrieval.embeddings import ImageEmbedder

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class EnrichmentJob:
    frame_id: UUID
    session_id: UUID
    # Enhanced, UNBLURRED picture for OCR. Memory only; set to None as soon as it is not needed.
    image: np.ndarray | None
    # The stored (face-blurred) JPEG, for the embedding.
    stored_jpeg: bytes
    object_count: int
    stored_monotonic: float
    # For "did the scene change since the last OCR'd frame": perceptual hash of the picture
    # (None = unknown, always OCR) and the labels of the objects found in it.
    phash: int | None = None
    object_labels: frozenset[str] = frozenset()
    # Set by the queue when the job enters it: None = read the text, else why OCR is skipped.
    ocr_unchanged: dict[str, Any] | None = None
    ocr_reason: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class OcrPolicy:
    """When and how big OCR runs. The defaults read every frame at full size (used by tests);
    the app passes the configured values (OCR_MAX_SIDE, OCR_SCENE_MIN_HAMMING,
    OCR_MAX_INTERVAL_S)."""

    max_side: int = 0
    scene_min_hamming: int = 0
    max_interval_s: float = 0.0


@dataclass(frozen=True, slots=True)
class _LastOcr:
    frame_id: UUID
    phash: int
    labels: frozenset[str]
    at: float  # stored_monotonic of that frame


class EnrichmentSink(Protocol):
    async def save_enrichment(
        self,
        frame_id: UUID,
        *,
        texts: list[TextBox],
        embedding: list[float] | None,
        embedding_model: str | None,
        informative: bool | None,
        events: list[NewEvent],
    ) -> bool:
        """Write the results. `informative=None` leaves the column as it is. Returns False when
        the frame no longer exists (deleted by retention meanwhile)."""
        ...


class EnrichmentQueue:
    def __init__(
        self,
        reader: TextReader | None,
        embedder: ImageEmbedder | None,
        sink: EnrichmentSink,
        bus: EventBus,
        max_waiting: int,
        policy: OcrPolicy | None = None,
    ) -> None:
        self._reader = reader
        self._embedder = embedder
        self._sink = sink
        self._bus = bus
        self._max_waiting = max_waiting
        self._policy = policy or OcrPolicy()
        self._last_ocr: dict[UUID, _LastOcr] = {}  # per session
        self._waiting: deque[EnrichmentJob] = deque()
        self._wake = asyncio.Event()
        # Arabic OCR (0.13.1): asked once per frame; set by the app (the phone's language).
        self.arabic_wanted: Callable[[], bool] | None = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="enrichment")
        self._task: asyncio.Task[None] | None = None
        self._side_tasks: set[asyncio.Task[None]] = set()
        self.processed = 0
        self.skipped = 0  # dropped because the queue was full
        self.ocr_runs = 0
        self.ocr_unchanged = 0  # OCR skipped because the scene had not changed
        self.ocr_paused = 0  # OCR skipped because a question was being answered
        self._pauses = 0  # questions being answered right now

    @property
    def depth(self) -> int:
        return len(self._waiting)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="enrichment")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        for job in self._waiting:
            job.image = None
        self._waiting.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def submit(self, job: EnrichmentJob) -> None:
        """Queue a stored frame (called on the event loop). Never blocks: when the queue is
        full the oldest waiting job is dropped and its unblurred picture released. A frame of
        an unchanged scene releases its picture here and waits only for its embedding."""
        if self._reader is not None and job.image is not None:
            read, why = self._scene_check(job)
            if read:
                job.ocr_reason = why
                if job.phash is not None:
                    self._last_ocr[job.session_id] = _LastOcr(
                        job.frame_id, job.phash, job.object_labels, job.stored_monotonic
                    )
            else:
                job.ocr_unchanged = why
                job.image = None  # not read: release the unblurred picture now
        while len(self._waiting) >= self._max_waiting:
            oldest = self._waiting.popleft()
            oldest.image = None  # release the unblurred picture now
            self._forget_reference(oldest)
            self.skipped += 1
            self._spawn(self._record_skipped(oldest))
        self._waiting.append(job)
        self._wake.set()

    # ------------------------------------------------------------------ internals

    @property
    def paused(self) -> bool:
        return self._pauses > 0

    def pause(self) -> None:
        """A question is being answered: skip OCR until `resume` (calls are counted)."""
        self._pauses += 1

    def resume(self) -> None:
        self._pauses = max(0, self._pauses - 1)

    def _forget_reference(self, job: EnrichmentJob) -> None:
        """The frame the next ones are compared with was not read after all (dropped from the
        queue or OCR failed): clear it, so the next frame of the session is read."""
        last = self._last_ocr.get(job.session_id)
        if last is not None and last.frame_id == job.frame_id:
            del self._last_ocr[job.session_id]

    def _scene_check(self, job: EnrichmentJob) -> tuple[bool, dict[str, Any]]:
        """(run OCR?, why) — compared with the last frame of the same session sent to OCR."""
        last = self._last_ocr.get(job.session_id)
        if last is None or job.phash is None:
            return True, {"reason": "first" if last is None else "no_phash"}
        distance = hamming(job.phash, last.phash)
        age_s = round(job.stored_monotonic - last.at, 2)
        why: dict[str, Any] = {"distance": distance, "age_s": age_s}
        if distance >= self._policy.scene_min_hamming:
            return True, {**why, "reason": "scene_changed"}
        if job.object_labels != last.labels:
            return True, {**why, "reason": "objects_changed"}
        if age_s >= self._policy.max_interval_s:
            return True, {**why, "reason": "interval"}
        return False, why

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._side_tasks.add(task)
        task.add_done_callback(self._side_tasks.discard)

    async def _record_skipped(self, job: EnrichmentJob) -> None:
        event = NewEvent(
            session_id=job.session_id,
            step="enrichment_skipped",
            kept=False,
            frame_id=job.frame_id,
            duration_ms=round((time.monotonic() - job.stored_monotonic) * 1000, 1),
            detail={"reason": "queue_full", "ocr": job.ocr_reason or job.ocr_unchanged},
        )
        try:
            await self._sink.save_enrichment(
                job.frame_id,
                texts=[],
                embedding=None,
                embedding_model=None,
                informative=None,
                events=[event],
            )
        except Exception:
            logger.exception("could not record a skipped enrichment")
        self._bus.publish(
            "frame.enrichment_skipped", frame_id=str(job.frame_id), session_id=str(job.session_id)
        )

    async def _loop(self) -> None:
        while True:
            while not self._waiting:
                self._wake.clear()
                await self._wake.wait()
            job = self._waiting.popleft()
            try:
                await self._enrich(job)
            except Exception:  # database hiccup etc.: keep the worker alive
                logger.exception("enrichment failed for frame %s", job.frame_id)
            finally:
                job.image = None

    async def _enrich(self, job: EnrichmentJob) -> None:
        loop = asyncio.get_running_loop()
        events: list[NewEvent] = []

        def event(step: str, kept: bool, ms: float | None, detail: dict | None = None) -> None:
            events.append(
                NewEvent(
                    session_id=job.session_id,
                    step=step,
                    kept=kept,
                    frame_id=job.frame_id,
                    duration_ms=ms,
                    detail=detail,
                )
            )

        # 1. text, from the unblurred picture — which is released right after
        texts: list[TextBox] = []
        ocr_ok = False
        start = time.perf_counter()
        image, job.image = job.image, None
        if job.ocr_unchanged is not None:
            self.ocr_unchanged += 1
            event("ocr_skipped_unchanged", True, None, job.ocr_unchanged)
        elif self._reader is None or image is None:
            event("ocr", False, None, {"reason": "model_not_loaded"})
        elif self.paused:
            # A question is being answered: no OCR now. The frame was chosen as the scene
            # reference but is not read, so the next frame is compared with nothing.
            self.ocr_paused += 1
            self._forget_reference(job)
            event("ocr_skipped_question", True, None, job.ocr_reason)
        else:
            # Arabic (0.13.1): a second recognizer on the same boxes, only while the phone's
            # language is Arabic.
            arabic = bool(self.arabic_wanted and self.arabic_wanted())
            arabic = arabic and getattr(self._reader, "has_arabic", False)
            try:
                texts = await loop.run_in_executor(
                    self._executor,
                    read_downscaled,
                    self._reader,
                    image,
                    self._policy.max_side,
                    arabic,
                )
                ocr_ok = True
                self.ocr_runs += 1
                detail = {"texts": len(texts), **(job.ocr_reason or {})}
                if arabic:
                    detail["arabic"] = True
                    detail["arabic_ms"] = getattr(self._reader, "last_arabic_ms", None)
                    detail["arabic_texts"] = sum(t.language == "ar" for t in texts)
                event("ocr", True, _ms(start), detail)
            except Exception as exc:
                self._forget_reference(job)
                logger.exception("OCR failed for frame %s; kept without text", job.frame_id)
                event("ocr", False, _ms(start), {"reason": type(exc).__name__})
        del image  # the unblurred picture is gone from here on

        # 2. embedding, from the stored blurred JPEG
        embedding: list[float] | None = None
        model_name: str | None = None
        start = time.perf_counter()
        if self._embedder is None:
            event("embedding", False, None, {"reason": "model_not_loaded"})
        else:
            try:
                embedding = await loop.run_in_executor(
                    self._executor, self._embedder.embed_jpeg, job.stored_jpeg
                )
                model_name = self._embedder.model_name
                event("embedding", True, _ms(start))
            except Exception as exc:
                logger.exception("embedding failed for frame %s", job.frame_id)
                event("embedding", False, _ms(start), {"reason": type(exc).__name__})

        # 3. informative = text or objects. Without a working OCR the object count decides.
        informative = bool(texts) or job.object_count > 0
        waited_ms = round((time.monotonic() - job.stored_monotonic) * 1000, 1)
        event("enriched", True, waited_ms, {"texts": len(texts), "ocr": ocr_ok})
        exists = await self._sink.save_enrichment(
            job.frame_id,
            texts=texts,
            embedding=embedding,
            embedding_model=model_name,
            informative=informative,
            events=events,
        )
        self.processed += 1
        if exists:
            self._bus.publish(
                "frame.enriched",
                frame_id=str(job.frame_id),
                session_id=str(job.session_id),
                informative=informative,
                texts=len(texts),
                objects=job.object_count,
                has_embedding=embedding is not None,
                seconds_after_stored=round(waited_ms / 1000, 2),
            )


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)
