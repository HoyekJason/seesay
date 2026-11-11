"""Quality checks and the pipeline's bookkeeping (events, dedupe, queue, failure clean-up)."""

import asyncio
import threading
import uuid

import cv2
import numpy as np
import pytest

from app.core.config import Thresholds
from app.processing.quality import assess, hamming, phash, to_quality_gray
from app.workers.analysis import AnalysisQueue, QueueFullError
from tests.processing.helpers import (
    FakeFaces,
    MemorySink,
    frame_input,
    make_pipeline,
    make_settings,
    sharp_image,
)

# ------------------------------------------------------------------ quality


def test_quality_gray_has_a_640_px_long_side_in_both_orientations() -> None:
    assert to_quality_gray(sharp_image(1280, 720), 640).shape == (360, 640)
    assert to_quality_gray(sharp_image(720, 1280), 640).shape == (640, 360)
    assert to_quality_gray(sharp_image(320, 240), 640).shape == (240, 320)  # never upscaled


def test_sharp_image_passes_and_blurred_dark_bright_are_rejected() -> None:
    thresholds = Thresholds()
    sharp = sharp_image()
    assert assess(sharp, thresholds).reason is None
    assert assess(cv2.GaussianBlur(sharp, (0, 0), 12), thresholds).reason == "blurry"
    assert assess(sharp // 8, thresholds).reason == "too_dark"
    bright = np.clip(sharp.astype(np.int16) // 8 + 225, 0, 255).astype(np.uint8)
    assert assess(bright, thresholds).reason == "too_bright"


def test_phash_is_stable_for_small_changes_and_differs_for_other_scenes() -> None:
    gray = to_quality_gray(sharp_image(seed=1), 640)
    brighter = cv2.add(gray, 6)
    other = to_quality_gray(sharp_image(seed=2), 640)
    assert hamming(phash(gray), phash(brighter)) < 10
    assert hamming(phash(gray), phash(other)) >= 10


# ------------------------------------------------------------------ pipeline bookkeeping


def test_rejected_quality_stores_nothing_but_records_why() -> None:
    pipeline, storage, sink, bus = make_pipeline()

    async def run():
        async with bus.subscribe() as queue:
            result = await pipeline.ingest(frame_input(cv2.GaussianBlur(sharp_image(), (0, 0), 12)))
            return result, queue.get_nowait()

    result, event = asyncio.run(run())
    assert not result.stored and result.reason == "blurry"
    assert storage.objects == {} and sink.frames == []
    assert event["type"] == "frame.rejected" and event["reason"] == "blurry"
    total = next(e for e in sink.events if e.step == "total")
    assert total.kept is False and total.detail["reason"] == "blurry" and total.frame_id is None


def test_invalid_jpeg_is_rejected() -> None:
    pipeline, storage, _, _ = make_pipeline()
    result = asyncio.run(pipeline.ingest(frame_input(jpeg=b"\xff\xd8\xff not really a jpeg")))
    assert not result.stored and result.reason == "invalid_image"
    assert storage.objects == {}


def test_stored_frame_records_every_step_and_publishes_an_event() -> None:
    settings = make_settings(frame_retention_minutes=30)
    pipeline, storage, sink, bus = make_pipeline(settings=settings)
    inp = frame_input(client={"blur_score": 321.0, "counters": {"checked": 4}})

    async def run():
        async with bus.subscribe() as queue:
            return await pipeline.ingest(inp), queue.get_nowait()

    result, event = asyncio.run(run())
    assert result.stored and result.frame is not None
    frame = sink.frames[0]
    assert set(storage.objects) == {frame.object_key, frame.thumb_key}
    assert frame.object_key == f"frames/{inp.session_id}/{frame.id}.jpg"
    assert (frame.width, frame.height) == (1280, 720)
    assert frame.size_bytes == len(storage.objects[frame.object_key])
    minutes = (frame.expires_at - inp.captured_at).total_seconds() / 60
    assert 29.9 < minutes < 30.1

    steps = [e.step for e in sink.events]
    assert steps == [
        "phone_filter",
        "decode",
        "quality",
        "faces",
        "persons",
        "blur",
        "encode",
        "recheck",
        "store",
        "total",
    ]
    assert all(e.frame_id == frame.id and e.strategy == "hybrid" and e.kept for e in sink.events)
    assert all(e.duration_ms is not None for e in sink.events if e.step != "phone_filter")
    assert next(e for e in sink.events if e.step == "total").bytes == len(inp.jpeg)
    assert event["type"] == "frame.stored" and event["frame_id"] == str(frame.id)


def test_server_sampling_drops_near_duplicates_of_the_last_stored_frame() -> None:
    pipeline, storage, _, _ = make_pipeline()
    session = uuid.uuid4()

    def sample(seed: int):
        return asyncio.run(
            pipeline.ingest(
                frame_input(
                    session_id=session,
                    source="server",
                    jpeg=None,
                    image=sharp_image(seed=seed),
                    dedupe=True,
                )
            )
        )

    assert sample(1).stored
    again = sample(1)
    assert not again.stored and again.reason == "duplicate"
    assert sample(2).stored  # a different scene is kept
    assert len(storage.objects) == 4


def test_objects_are_removed_again_when_the_database_write_fails() -> None:
    pipeline, storage, _, _ = make_pipeline(sink=MemorySink(fail=True))
    with pytest.raises(ConnectionError):
        asyncio.run(pipeline.ingest(frame_input()))
    assert storage.log == ["put", "put"] and storage.objects == {}


def test_full_queue_refuses_new_frames_without_blocking() -> None:
    release = threading.Event()

    class SlowFaces(FakeFaces):
        def detect(self, image_bgr):
            release.wait(5)
            return []

    pipeline, storage, _, _ = make_pipeline(faces=SlowFaces([]), queue=AnalysisQueue(1, 2))

    async def run():
        first = asyncio.create_task(pipeline.ingest(frame_input()))
        second = asyncio.create_task(pipeline.ingest(frame_input()))
        await asyncio.sleep(0.05)
        assert pipeline.queue_depth == 2
        with pytest.raises(QueueFullError):
            await pipeline.ingest(frame_input())
        release.set()
        return await asyncio.gather(first, second)

    results = asyncio.run(run())
    assert all(r.stored for r in results) and pipeline.queue_depth == 0
    assert len(storage.objects) == 4
