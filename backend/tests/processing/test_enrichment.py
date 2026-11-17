"""Stage 2 — enrichment: OCR on the unblurred picture held in memory, the embedding from the
stored blurred image, `informative`, the bounded queue, failures, and the privacy rule:

    no image bytes and no embedding derived from the unblurred picture are ever written;
    OCR text and object labels from it are allowed.
"""

import asyncio
import threading
import time
import uuid

import numpy as np
import pytest

from app.core.events import EventBus
from app.processing.faces import Box, Detection
from app.processing.ocr import TextBox, guess_language
from app.workers.enrichment import EnrichmentJob, EnrichmentQueue
from tests.processing.helpers import (
    FakeFaces,
    FakePersons,
    MemorySink,
    MemoryStorage,
    frame_input,
    from_jpeg,
    make_pipeline,
    sharp_image,
)

FACE = Box(500, 200, 160, 200)
LINE = TextBox("SORTIE", 0.93, Box(100, 50, 200, 60), None)
ORIGINAL = sharp_image()


def detail(image: np.ndarray, box: Box) -> float:
    return float(image[box.y : box.y + box.h, box.x : box.x + box.w].std())


class FakeReader:
    def __init__(self, lines=None, fail: bool = False, gate: threading.Event | None = None):
        self.lines = [LINE] if lines is None else lines
        self.fail, self.gate = fail, gate
        self.seen: list[np.ndarray] = []

    def read(self, image_bgr: np.ndarray) -> list[TextBox]:
        self.seen.append(image_bgr.copy())
        if self.gate is not None:
            self.gate.wait(5)
        if self.fail:
            raise RuntimeError("ocr exploded")
        return list(self.lines)


class FakeEmbedder:
    model_name = "fake-clip"

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.seen: list[bytes] = []

    def embed_jpeg(self, jpeg: bytes) -> list[float]:
        self.seen.append(jpeg)
        if self.fail:
            raise RuntimeError("embedder exploded")
        return [0.5] * 512


async def until(condition, limit_s: float = 5.0) -> None:
    """Wait for a condition on the queue's counters (tests only)."""
    async with asyncio.timeout(limit_s):
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.01)


def job(object_count: int = 0, image: np.ndarray | None = None) -> EnrichmentJob:
    return EnrichmentJob(
        frame_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        image=ORIGINAL.copy() if image is None else image,
        stored_jpeg=b"\xff\xd8\xff stored blurred jpeg",
        object_count=object_count,
        stored_monotonic=time.monotonic(),
    )


async def run_queue(
    reader, embedder, jobs, *, max_waiting: int = 4, sink: MemorySink | None = None
):
    sink = MemorySink()
    bus = EventBus()
    queue = EnrichmentQueue(reader, embedder, sink, bus, max_waiting)
    events: list[dict] = []
    async with bus.subscribe() as stream:
        queue.start()
        for item in jobs:
            queue.submit(item)
        await until(lambda: not (queue.processed + queue.skipped < len(jobs) or queue.depth))
        await asyncio.sleep(0.05)  # let side tasks (skip records) finish
        while not stream.empty():
            events.append(stream.get_nowait())
    await queue.stop()
    return queue, sink, events


# ------------------------------------------------------------------ one frame


def test_enrichment_reads_text_embeds_the_stored_jpeg_and_marks_informative() -> None:
    reader, embedder = FakeReader(), FakeEmbedder()
    item = job()
    queue, sink, events = asyncio.run(run_queue(reader, embedder, [item]))

    saved = sink.enrichments[0]
    assert saved["frame_id"] == item.frame_id
    assert saved["texts"] == [LINE] and saved["informative"] is True
    assert saved["embedding"] == [0.5] * 512 and saved["embedding_model"] == "fake-clip"
    assert embedder.seen == [item.stored_jpeg]  # the stored bytes, nothing else
    assert [e.step for e in sink.events] == ["ocr", "embedding", "enriched"]
    assert all(e.kept and e.frame_id == item.frame_id for e in sink.events)
    enriched = sink.events[-1]
    assert enriched.duration_ms is not None and enriched.duration_ms >= 0  # stored -> enriched
    event = next(e for e in events if e["type"] == "frame.enriched")
    assert event["frame_id"] == str(item.frame_id) and event["informative"] is True
    assert event["texts"] == 1 and event["has_embedding"] is True
    assert queue.processed == 1 and queue.skipped == 0


@pytest.mark.parametrize(
    ("lines", "objects", "informative"),
    [([LINE], 0, True), ([], 2, True), ([], 0, False)],
)
def test_informative_means_text_or_at_least_one_object(lines, objects, informative) -> None:
    _, sink, _ = asyncio.run(run_queue(FakeReader(lines), FakeEmbedder(), [job(objects)]))
    assert sink.enrichments[0]["informative"] is informative


def test_the_unblurred_picture_is_released_as_soon_as_ocr_finishes() -> None:
    item = job()
    asyncio.run(run_queue(FakeReader(), FakeEmbedder(), [item]))
    assert item.image is None


# ------------------------------------------------------------------ failures keep the frame


def test_ocr_failure_keeps_the_frame_and_records_the_failed_step() -> None:
    item = job(object_count=1)
    _, sink, events = asyncio.run(run_queue(FakeReader(fail=True), FakeEmbedder(), [item]))
    saved = sink.enrichments[0]
    assert saved["texts"] == [] and saved["embedding"] is not None  # embedding still done
    assert saved["informative"] is True  # it has an object
    ocr = next(e for e in sink.events if e.step == "ocr")
    assert ocr.kept is False and ocr.detail == {"reason": "RuntimeError"}
    assert item.image is None  # released even though OCR failed
    assert any(e["type"] == "frame.enriched" for e in events)


def test_embedding_failure_keeps_the_frame_and_the_text() -> None:
    _, sink, _ = asyncio.run(run_queue(FakeReader(), FakeEmbedder(fail=True), [job()]))
    saved = sink.enrichments[0]
    assert saved["texts"] == [LINE] and saved["embedding"] is None
    step = next(e for e in sink.events if e.step == "embedding")
    assert step.kept is False and step.detail == {"reason": "RuntimeError"}


def test_missing_models_are_recorded_not_fatal() -> None:
    item = job()
    _, sink, _ = asyncio.run(run_queue(None, None, [item]))
    saved = sink.enrichments[0]
    assert saved["texts"] == [] and saved["embedding"] is None and saved["informative"] is False
    reasons = {e.step: e.detail for e in sink.events if not e.kept}
    assert reasons == {
        "ocr": {"reason": "model_not_loaded"},
        "embedding": {"reason": "model_not_loaded"},
    }
    assert item.image is None


# ------------------------------------------------------------------ bounded queue


def test_full_queue_drops_the_oldest_waiting_frame_and_releases_its_picture() -> None:
    gate = threading.Event()
    reader = FakeReader(gate=gate)  # the worker is stuck on the first frame

    async def go():
        sink, bus = MemorySink(), EventBus()
        queue = EnrichmentQueue(reader, FakeEmbedder(), sink, bus, 2)
        queue.start()
        jobs = [job() for _ in range(5)]
        queue.submit(jobs[0])
        await asyncio.sleep(0.1)  # the worker picks up job 0 and blocks in OCR
        for item in jobs[1:]:
            queue.submit(item)  # 1, 2 wait; 3 pushes out 1; 4 pushes out 2
        assert queue.depth == 2 and queue.skipped == 2
        assert jobs[1].image is None and jobs[2].image is None  # released at once
        assert jobs[3].image is not None and jobs[4].image is not None
        gate.set()
        await until(lambda: not (queue.processed < 3))
        await asyncio.sleep(0.05)
        await queue.stop()
        return jobs, sink

    jobs, sink = asyncio.run(go())
    skipped = [e for e in sink.events if e.step == "enrichment_skipped"]
    assert {e.frame_id for e in skipped} == {jobs[1].frame_id, jobs[2].frame_id}
    assert all(not e.kept and e.detail == {"reason": "queue_full"} for e in skipped)
    enriched = {e.frame_id for e in sink.events if e.step == "enriched"}
    assert enriched == {jobs[0].frame_id, jobs[3].frame_id, jobs[4].frame_id}  # newest kept
    assert all(item.image is None for item in jobs)


def test_stopping_releases_every_waiting_picture() -> None:
    gate = threading.Event()

    async def go():
        queue = EnrichmentQueue(FakeReader(gate=gate), None, MemorySink(), EventBus(), 4)
        queue.start()
        jobs = [job() for _ in range(3)]
        for item in jobs:
            queue.submit(item)
        await asyncio.sleep(0.1)
        gate.set()
        await queue.stop()
        return jobs

    assert all(item.image is None for item in asyncio.run(go())[1:])


# ------------------------------------------------------------------ pipeline -> enrichment, privacy


class Collector:
    """Enricher double: keeps what the pipeline hands to stage 2."""

    def __init__(self) -> None:
        self.jobs: list[EnrichmentJob] = []

    def submit(self, item: EnrichmentJob) -> None:
        self.jobs.append(item)


def test_pipeline_hands_the_unblurred_picture_only_to_the_enrichment_queue() -> None:
    collector = Collector()
    chair = Detection("chair", 0.9, Box(100, 300, 200, 300))
    persons = FakePersons([])
    persons.detect = lambda image, labels=None: [chair]  # type: ignore[method-assign]
    pipeline, storage, sink, _ = make_pipeline(
        faces=FakeFaces([FACE]), persons=persons, enricher=collector
    )
    result = asyncio.run(pipeline.ingest(frame_input(jpeg=None, image=ORIGINAL.copy())))
    assert result.stored

    (item,) = collector.jobs
    frame = sink.frames[0]
    assert item.frame_id == frame.id and item.object_count == 1
    # OCR gets the UNBLURRED picture: the face area still has its detail
    assert item.image is not None and detail(item.image, FACE) > detail(ORIGINAL, FACE) * 0.9
    # the embedding input is exactly the stored, blurred file
    assert item.stored_jpeg == storage.objects[frame.object_key]
    assert detail(from_jpeg(item.stored_jpeg), FACE) < detail(ORIGINAL, FACE) / 4


def test_a_rejected_frame_is_not_enriched() -> None:
    collector = Collector()
    pipeline, _, _, _ = make_pipeline(faces=FakeFaces([FACE], fail=True), enricher=collector)
    assert not asyncio.run(pipeline.ingest(frame_input())).stored
    assert collector.jobs == []


def test_no_image_bytes_and_no_embedding_from_the_unblurred_picture_are_written() -> None:
    """The precise privacy rule. Written = object storage or the database sink.

    - image bytes: only the pipeline's two blurred JPEGs are ever put into storage, and the
      enrichment stage writes no object at all;
    - embedding: its only input is the stored blurred JPEG;
    - allowed: OCR text and object labels read from the unblurred picture.
    """
    reader, embedder = FakeReader(), FakeEmbedder()

    async def go():
        storage, sink, bus = MemoryStorage(), MemorySink(), EventBus()
        queue = EnrichmentQueue(reader, embedder, sink, bus, 4)
        queue.start()
        pipeline, _, _, _ = make_pipeline(
            faces=FakeFaces([FACE]), storage=storage, sink=sink, enricher=queue
        )
        result = await pipeline.ingest(frame_input(jpeg=None, image=ORIGINAL.copy()))
        await until(lambda: not (queue.processed < 1))
        await queue.stop()
        return result, storage, sink

    result, storage, sink = asyncio.run(go())
    assert result.stored
    frame = sink.frames[0]

    # 1. image bytes: exactly two objects, both blurred, both written before stage 2 ran
    assert set(storage.objects) == {frame.object_key, frame.thumb_key}
    assert storage.log == ["put", "put"]
    for data in storage.objects.values():
        image = from_jpeg(data)
        scale = image.shape[1] / ORIGINAL.shape[1]
        box = Box(*(round(v * scale) for v in (FACE.x, FACE.y, FACE.w, FACE.h)))
        assert detail(image, box) < detail(ORIGINAL, FACE) / 4

    # 2. embedding: computed from the stored blurred file, and only from it
    assert embedder.seen == [storage.objects[frame.object_key]]

    # 3. OCR did see the unblurred picture — and what it produced is text, not pixels
    assert len(reader.seen) == 1 and detail(reader.seen[0], FACE) > detail(ORIGINAL, FACE) * 0.9
    saved = sink.enrichments[0]
    assert saved["texts"] == [LINE]
    assert isinstance(saved["texts"][0].text, str)

    # 4. nothing the sink received contains an image array or image bytes
    def carries_pixels(value) -> bool:
        if isinstance(value, np.ndarray | bytes | bytearray | memoryview):
            return True
        if isinstance(value, dict):
            return any(carries_pixels(v) for v in value.values())
        if isinstance(value, list | tuple):
            return any(carries_pixels(v) for v in value) and not all(
                isinstance(v, float) for v in value
            )
        return False

    assert not any(carries_pixels(e.detail) for e in sink.events)
    assert not carries_pixels({k: v for k, v in saved.items() if k != "embedding"})


def test_language_is_marked_french_only_on_french_characters() -> None:
    assert guess_language("Sortie de secours") is None
    assert guess_language("Entrée") == "fr" and guess_language("Reçu") == "fr"
