"""Stage 2 — enrichment: text (OCR) and the embedding for a frame that is ALREADY stored.

Runs on its own worker thread, so slow text reading can never hold up the storage pipeline
or the live stream.

For each stored frame:
  1. OCR on the enhanced UNBLURRED picture. That picture exists only in this queue, in memory,
     and is released as soon as OCR finishes or the job is skipped. It is never written.
  2. Embedding from the STORED, face-blurred JPEG (the exact bytes that were written).
  3. `frames.informative` = has OCR text or at least one detected object; `frame.enriched` event.

The queue is small and bounded (ENRICHMENT_QUEUE_SIZE, 4). When it is full, the OLDEST waiting
job is dropped: its picture is released and `enrichment_skipped` is recorded for that frame —
recent frames matter more than old ones. If OCR or the embedding fails, the frame stays stored
without that data and the failed step is recorded; only face-detection failures drop a frame.

Events written to `pipeline_events`: `ocr`, `embedding`, `enriched` (duration = seconds from
"frame stored" to "frame enriched", in ms) and `enrichment_skipped`.
"""

import asyncio
import contextlib
import logging
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

import numpy as np

from app.core.events import EventBus
from app.database.repositories.frames import NewEvent
from app.processing.ocr import TextBox, TextReader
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
    ) -> None:
        self._reader = reader
        self._embedder = embedder
        self._sink = sink
        self._bus = bus
        self._max_waiting = max_waiting
        self._waiting: deque[EnrichmentJob] = deque()
        self._wake = asyncio.Event()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="enrichment")
        self._task: asyncio.Task[None] | None = None
        self._side_tasks: set[asyncio.Task[None]] = set()
        self.processed = 0
        self.skipped = 0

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
        full the oldest waiting job is dropped and its unblurred picture released."""
        while len(self._waiting) >= self._max_waiting:
            oldest = self._waiting.popleft()
            oldest.image = None  # release the unblurred picture now
            self.skipped += 1
            self._spawn(self._record_skipped(oldest))
        self._waiting.append(job)
        self._wake.set()

    # ------------------------------------------------------------------ internals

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
            detail={"reason": "queue_full"},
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
        if self._reader is None or image is None:
            event("ocr", False, None, {"reason": "model_not_loaded"})
        else:
            try:
                texts = await loop.run_in_executor(self._executor, self._reader.read, image)
                ocr_ok = True
                event("ocr", True, _ms(start), {"texts": len(texts)})
            except Exception as exc:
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
