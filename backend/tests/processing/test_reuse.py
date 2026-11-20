"""Reusing the live privacy filter's detection in the storage pipeline.

The boxes are reused only for the exact picture they were found in. Without a live result the
pipeline detects by itself; a frame is never stored without one or the other. The re-check on
the stored JPEG runs in both cases.
"""

import asyncio
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from av import VideoFrame

from app.core.config import Settings
from app.core.events import EventBus
from app.processing.faces import Box, FrameDetections, YuNetFaceDetector
from app.processing.loader import Detectors, load_detectors, weights_path
from app.streaming.grabber import LatestFrame
from app.streaming.live_blur import LivePrivacyFilter
from app.streaming.manager import StreamManager
from app.streaming.stills import decode_still
from app.workers import sampler as sampler_module
from app.workers.sampler import ServerSampler
from tests.processing.helpers import (
    FakeFaces,
    FakePersons,
    FakeRecheck,
    frame_input,
    from_jpeg,
    make_pipeline,
    sharp_image,
    to_jpeg,
)
from tests.processing.test_faces import FACE_PHOTOS, _read
from tests.streaming.helpers import wait_until

FACE = Box(500, 200, 160, 200)
PERSON = Box(900, 100, 200, 500)
HEAD = Box(900, 100, 200, 150)


def detail(image, box: Box) -> float:
    return float(image[box.y : box.y + box.h, box.x : box.x + box.w].std())


def found(width: int = 1280, height: int = 720) -> FrameDetections:
    return FrameDetections(faces=(FACE,), persons=(PERSON,), width=width, height=height)


def server_input(image, detections: FrameDetections | None):
    return frame_input(jpeg=None, image=image, source="server", detections=detections)


# ------------------------------------------------------------------ pipeline logic (fakes)


def test_reused_boxes_replace_the_pipelines_own_detection() -> None:
    log: list[str] = []
    pipeline, storage, sink, _ = make_pipeline(
        faces=FakeFaces([], log), persons=FakePersons([], log), recheck=FakeRecheck()
    )
    original = sharp_image()
    result = asyncio.run(pipeline.ingest(server_input(original, found())))

    assert result.stored and result.frame is not None and result.frame.faces_blurred == 2
    assert log == []  # the pipeline's detectors were not run
    steps = [e.step for e in sink.events]
    assert steps == ["quality", "reuse", "blur", "encode", "recheck", "store", "total"]
    reuse = next(e for e in sink.events if e.step == "reuse")
    assert reuse.detail == {"faces": 1, "persons": 1, "objects": 0}
    stored = from_jpeg(storage.objects[sink.frames[0].object_key])
    assert detail(stored, FACE) < detail(original, FACE) / 4  # face from the reused box
    assert detail(stored, HEAD) < detail(original, HEAD) / 4  # head-area backup still applied


def test_without_a_live_result_the_pipeline_detects_by_itself() -> None:
    log: list[str] = []
    pipeline, _, sink, _ = make_pipeline(faces=FakeFaces([FACE], log), persons=FakePersons([], log))
    result = asyncio.run(pipeline.ingest(server_input(sharp_image(), None)))
    assert result.stored and log == ["faces", "persons"]
    steps = [e.step for e in sink.events]
    assert "reuse" not in steps and "faces" in steps and "persons" in steps


def test_boxes_from_a_picture_of_another_size_are_not_trusted() -> None:
    log: list[str] = []
    pipeline, _, sink, _ = make_pipeline(faces=FakeFaces([FACE], log), persons=FakePersons([], log))
    result = asyncio.run(pipeline.ingest(server_input(sharp_image(), found(640, 360))))
    assert result.stored and log == ["faces", "persons"]
    assert "reuse" not in [e.step for e in sink.events]


def test_the_stored_jpeg_is_rechecked_when_boxes_are_reused() -> None:
    missed = Box(60, 60, 70, 80)
    recheck = FakeRecheck([[missed]])
    pipeline, storage, sink, _ = make_pipeline(recheck=recheck)
    original = sharp_image()
    result = asyncio.run(pipeline.ingest(server_input(original, found())))
    assert result.stored and recheck.calls == 2
    recheck_detail = dict(next(e for e in sink.events if e.step == "recheck").detail)
    assert [i["source"] for i in recheck_detail.pop("items")] == ["recheck"]
    assert recheck_detail == {"rounds": 1, "regions_added": 1}
    stored = from_jpeg(storage.objects[sink.frames[0].object_key])
    assert detail(stored, missed) < detail(original, missed) / 4


def test_never_stored_without_a_live_result_or_own_detection() -> None:
    only_recheck = Detectors(faces=None, persons=None, recheck=FakeRecheck())
    # a live result is enough ...
    pipeline, storage, _, _ = make_pipeline(detectors=only_recheck)
    assert asyncio.run(pipeline.ingest(server_input(sharp_image(), found()))).stored
    assert len(storage.objects) == 2
    # ... neither one nor the other: nothing is stored
    pipeline, storage, sink, _ = make_pipeline(detectors=only_recheck)
    result = asyncio.run(pipeline.ingest(server_input(sharp_image(), None)))
    assert not result.stored and result.reason == "detectors_unavailable"
    assert storage.objects == {} and sink.frames == []
    # ... and the re-check detector is always required
    no_recheck = Detectors(faces=FakeFaces([]), persons=FakePersons([]), recheck=None)
    pipeline, storage, _, _ = make_pipeline(detectors=no_recheck)
    result = asyncio.run(pipeline.ingest(server_input(sharp_image(), found())))
    assert not result.stored and result.reason == "detectors_unavailable"
    assert storage.objects == {}


# ------------------------------------------------------------------ sampler and manager pairing


class FakeStream:
    def __init__(self) -> None:
        self.publisher_session_id: uuid.UUID | None = uuid.uuid4()
        self.latest: LatestFrame | None = None
        self.detected: tuple[LatestFrame, FrameDetections] | None = None

    def latest_frame(self) -> LatestFrame | None:
        return self.latest

    def latest_detected_frame(self):
        return self.detected


def live_frame(seed: int, at: float) -> LatestFrame:
    frame = VideoFrame.from_ndarray(sharp_image(seed=seed), format="bgr24")
    return LatestFrame(frame, datetime.now(UTC), at)


def test_sampler_prefers_the_analysed_picture_and_passes_its_boxes() -> None:
    log: list[str] = []
    pipeline, _, sink, _ = make_pipeline(faces=FakeFaces([], log), persons=FakePersons([], log))
    stream = FakeStream()
    now = time.monotonic()
    analysed = live_frame(1, now - 0.4)
    stream.detected = (analysed, found())
    stream.latest = live_frame(2, now)  # newer, not analysed yet
    sampler = ServerSampler(stream, pipeline, sample_fps=1)

    result = asyncio.run(sampler.sample_once())
    assert result is not None and result.stored
    assert log == [] and "reuse" in [e.step for e in sink.events]
    assert asyncio.run(sampler.sample_once()) is None  # the same analysed picture is not resampled


def test_sampler_falls_back_to_the_newest_picture_when_the_filter_lags() -> None:
    log: list[str] = []
    pipeline, _, sink, _ = make_pipeline(faces=FakeFaces([], log), persons=FakePersons([], log))
    stream = FakeStream()
    now = time.monotonic()
    stream.detected = (live_frame(1, now - sampler_module.MAX_DETECTED_LAG_S - 1), found())
    stream.latest = live_frame(2, now)
    sampler = ServerSampler(stream, pipeline, sample_fps=1)

    result = asyncio.run(sampler.sample_once())
    assert result is not None and result.stored
    assert log == ["faces", "persons"]  # own detection on the newest picture
    assert "reuse" not in [e.step for e in sink.events]


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_manager_pairs_boxes_with_the_exact_frame_object(anyio_backend) -> None:
    detectors = Detectors(
        faces=FakeFaces([]), persons=FakePersons([PERSON]), recheck=FakeFaces([FACE])
    )
    manager = StreamManager(Settings(_env_file=None), EventBus(), detectors)
    manager.start()
    try:
        assert manager.latest_detected_frame() is None
        publisher = await manager.publish_stills(uuid.uuid4())
        pushed = decode_still(to_jpeg(sharp_image()), 1920)
        manager.push_still(publisher, pushed, 1000, datetime.now(UTC))
        await wait_until(lambda: manager.latest_detected_frame() is not None, what="live result")
        analysed, boxes = manager.latest_detected_frame()
        assert analysed.frame is pushed  # the very frame object that was analysed
        assert (boxes.faces, boxes.persons) == ((FACE,), (PERSON,))
        assert (boxes.width, boxes.height) == (1280, 720)
        assert [(o.label, o.box) for o in boxes.objects] == [("person", PERSON)]
        await wait_until(lambda: manager.latest_frame() is not None, what="grabber frame")
        assert manager.latest_frame().frame is pushed  # ... which is the one local code samples
    finally:
        await manager.shutdown()


# ------------------------------------------------------------------ real photos


@pytest.fixture(scope="module")
def real():
    settings = Settings(_env_file=None)
    detectors = load_detectors(settings)
    if not detectors.ready:
        pytest.skip(f"model weights not available: {detectors.errors}")
    strict = YuNetFaceDetector(weights_path(settings, settings.yunet_model), score_threshold=0.3)
    lenient = settings.model_copy(deep=True)
    lenient.thresholds.blur_min_laplacian_var = 0
    lenient.thresholds.brightness_min, lenient.thresholds.brightness_max = 0, 255
    return lenient, detectors, strict


class MustNotRun:
    def detect(self, *args, **kwargs):
        raise AssertionError("the pipeline ran its own detection although boxes were reused")


@pytest.mark.parametrize("photo", FACE_PHOTOS, ids=lambda p: p.name)
def test_stored_frame_from_reused_boxes_passes_the_recheck(photo: Path, real) -> None:
    settings, detectors, strict = real
    frame = decode_still(to_jpeg(_read(photo), 95), 1920)
    live = LivePrivacyFilter(settings, detectors)
    try:
        _blurred, regions, boxes = live.blur(frame)  # what the live filter produces
    finally:
        live.shutdown()
    assert regions >= 1 and boxes.faces, f"{photo.name}: the live filter found no face"

    reuse_only = Detectors(faces=MustNotRun(), persons=MustNotRun(), recheck=detectors.recheck)
    pipeline, storage, sink, _ = make_pipeline(detectors=reuse_only, settings=settings)
    result = asyncio.run(pipeline.ingest(server_input(frame.to_ndarray(), boxes)))

    assert result.stored, result.reason
    assert "reuse" in [e.step for e in sink.events]
    stored = sink.frames[0]
    for name, key in (("image", stored.object_key), ("thumbnail", stored.thumb_key)):
        left = strict.detect(from_jpeg(storage.objects[key]))
        assert left == [], f"{photo.name}: face still detectable in the stored {name}: {left}"


@pytest.mark.parametrize("photo", FACE_PHOTOS[:3], ids=lambda p: p.name)
def test_a_frame_with_no_live_result_is_still_detected_and_blurred(photo: Path, real) -> None:
    settings, detectors, strict = real
    frame = decode_still(to_jpeg(_read(photo), 95), 1920)
    pipeline, storage, sink, _ = make_pipeline(detectors=detectors, settings=settings)
    result = asyncio.run(pipeline.ingest(server_input(frame.to_ndarray(), None)))

    assert result.stored, result.reason
    steps = {e.step: e for e in sink.events}
    assert "reuse" not in steps and steps["faces"].detail["faces"] >= 1
    assert result.frame is not None and result.frame.faces_blurred >= 1
    for key in (sink.frames[0].object_key, sink.frames[0].thumb_key):
        assert strict.detect(from_jpeg(storage.objects[key])) == []
