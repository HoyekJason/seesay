"""Rule 3 for the live stream: a viewer or a vision model only ever gets the face-blurred
picture; the original stays on the server for local processing; if a picture cannot be
blurred it is withheld and the dashboard is told."""

import asyncio
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import numpy as np
import pytest
from av import VideoFrame

from app.core.config import REPO_ROOT, Settings
from app.core.events import EventBus
from app.processing.faces import Box
from app.processing.loader import Detectors
from app.streaming.live_blur import (
    DETECTION_FAILED,
    MODELS_NOT_LOADED,
    LivePrivacyFilter,
    PrivacyFilterError,
)
from app.streaming.manager import StreamManager
from app.streaming.stills import decode_still
from tests.processing.helpers import FakeFaces, FakePersons, sharp_image, to_jpeg
from tests.streaming.helpers import wait_until

pytestmark = pytest.mark.anyio

FACE = Box(500, 200, 160, 200)
ORIGINAL = sharp_image(1280, 720)
JPEG = to_jpeg(ORIGINAL, 95)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def detail(image: np.ndarray, box: Box) -> float:
    return float(image[box.y : box.y + box.h, box.x : box.x + box.w].std())


def make_detectors(faces: FakeFaces | None = None, persons: FakePersons | None = None) -> Detectors:
    # The live filter uses the re-check detector (stricter threshold) and the person detector.
    return Detectors(
        faces=FakeFaces([]),
        persons=persons or FakePersons([]),
        recheck=faces or FakeFaces([FACE]),
    )


async def start_manager(detectors: Detectors | None) -> tuple[StreamManager, EventBus]:
    bus = EventBus()
    settings = Settings(_env_file=None, stream_stats_interval_s=0.5)
    manager = StreamManager(settings, bus, detectors)
    manager.start()
    return manager, bus


@pytest.fixture
async def running() -> AsyncIterator[tuple[StreamManager, EventBus]]:
    manager, bus = await start_manager(make_detectors())
    yield manager, bus
    await manager.shutdown()


def push(manager: StreamManager, publisher) -> None:
    manager.push_still(publisher, decode_still(JPEG, 1920), len(JPEG), datetime.now(UTC))


async def next_event(queue, wanted: str, limit_s: float = 5.0) -> dict:
    async with asyncio.timeout(limit_s):
        while True:
            event = await queue.get()
            if event["type"] == wanted:
                return event


async def test_viewers_get_the_blurred_picture_and_the_original_stays_local(running) -> None:
    manager, _ = running
    publisher = await manager.publish_stills(uuid.uuid4())
    source, _generation = await manager.subscribe_source(None)  # what every viewer reads
    push(manager, publisher)
    async with asyncio.timeout(5):
        seen = await source.recv()
    assert isinstance(seen, VideoFrame)
    shown = seen.to_ndarray()
    assert detail(shown, FACE) < detail(ORIGINAL, FACE) / 4  # the face area is blurred
    untouched = Box(0, 0, 300, 150)
    assert detail(shown, untouched) > detail(ORIGINAL, untouched) * 0.8  # the rest is intact

    # The original is still available to local processing, unblurred, and is another object.
    await wait_until(lambda: manager.latest_frame() is not None, what="grabber frame")
    local = manager.latest_frame()
    assert local is not None and local.frame is not seen
    assert detail(local.frame.to_ndarray(), FACE) > detail(ORIGINAL, FACE) * 0.8


async def test_the_frame_for_vision_models_is_the_blurred_one(running) -> None:
    manager, _ = running
    assert manager.latest_blurred_frame() is None  # no stream
    publisher = await manager.publish_stills(uuid.uuid4())
    push(manager, publisher)
    await wait_until(lambda: manager.latest_blurred_frame() is not None, what="blurred frame")
    for_model = manager.latest_blurred_frame()
    local = manager.latest_frame()
    assert for_model is not None and local is not None
    assert for_model.frame is not local.frame
    assert detail(for_model.frame.to_ndarray(), FACE) < detail(ORIGINAL, FACE) / 4
    assert for_model.captured_at is not None and for_model.age_s() < 5

    snapshot = manager.snapshot()
    assert snapshot["privacy_filter"] == "ok" and snapshot["frames_withheld"] == 0
    assert snapshot["live_blur_ms_median"] is not None
    assert snapshot["view_delay_ms_median"] is not None


@pytest.mark.parametrize(
    "detectors",
    [None, Detectors(faces=FakeFaces([]), persons=None, recheck=FakeFaces([FACE]))],
)
async def test_without_models_the_picture_is_withheld(detectors) -> None:
    manager, bus = await start_manager(detectors)
    try:
        async with bus.subscribe() as queue:
            session = uuid.uuid4()
            publisher = await manager.publish_stills(session)
            source, _ = await manager.subscribe_source(None)
            push(manager, publisher)
            event = await next_event(queue, "privacy.unavailable")
            assert event == {**event, "session_id": str(session), "reason": MODELS_NOT_LOADED}
            push(manager, publisher)
            await asyncio.sleep(0.2)

        with pytest.raises(TimeoutError):  # nothing reaches a viewer
            async with asyncio.timeout(0.3):
                await source.recv()
        assert manager.latest_blurred_frame() is None  # nothing for a vision model either
        snapshot = manager.snapshot()
        assert snapshot["privacy_filter"] == "unavailable"
        assert snapshot["privacy_reason"] == MODELS_NOT_LOADED
        assert snapshot["frames_withheld"] == 2
        # local processing still has the original
        await wait_until(lambda: manager.latest_frame() is not None, what="grabber frame")
    finally:
        await manager.shutdown()


async def test_a_failing_detector_withholds_then_recovers() -> None:
    faces = FakeFaces([FACE], fail=True)
    manager, bus = await start_manager(make_detectors(faces=faces))
    try:
        async with bus.subscribe() as queue:
            publisher = await manager.publish_stills(uuid.uuid4())
            source, _ = await manager.subscribe_source(None)
            push(manager, publisher)
            assert (await next_event(queue, "privacy.unavailable"))["reason"] == DETECTION_FAILED
            assert manager.latest_blurred_frame() is None

            faces.fail = False
            push(manager, publisher)
            await next_event(queue, "privacy.restored")
            async with asyncio.timeout(5):
                shown = (await source.recv()).to_ndarray()
            assert detail(shown, FACE) < detail(ORIGINAL, FACE) / 4
            assert manager.snapshot()["privacy_filter"] == "ok"
            assert manager.latest_blurred_frame() is not None
    finally:
        await manager.shutdown()


async def test_a_failing_person_detector_also_withholds() -> None:
    manager, bus = await start_manager(make_detectors(persons=FakePersons([], fail=True)))
    try:
        async with bus.subscribe() as queue:
            publisher = await manager.publish_stills(uuid.uuid4())
            push(manager, publisher)
            assert (await next_event(queue, "privacy.unavailable"))["reason"] == DETECTION_FAILED
    finally:
        await manager.shutdown()


def test_filter_blurs_the_head_of_a_person_without_a_detected_face() -> None:
    person = Box(900, 100, 200, 500)
    detectors = make_detectors(faces=FakeFaces([]), persons=FakePersons([person]))
    live = LivePrivacyFilter(Settings(_env_file=None), detectors)
    try:
        frame = decode_still(JPEG, 1920)
        blurred, regions, found = live.blur(frame)
        head = Box(900, 100, 200, 150)
        assert regions == 1 and blurred is not frame
        assert found.persons == (person,) and found.faces == ()
        assert (found.width, found.height) == (1280, 720)
        assert detail(blurred.to_ndarray(), head) < detail(ORIGINAL, head) / 4
        assert detail(frame.to_ndarray(), head) > detail(ORIGINAL, head) * 0.8  # input untouched
    finally:
        live.shutdown()


def test_filter_refuses_instead_of_passing_a_picture_through() -> None:
    live = LivePrivacyFilter(Settings(_env_file=None), None)
    try:
        assert not live.available
        with pytest.raises(PrivacyFilterError) as refused:
            live.blur(decode_still(JPEG, 1920))
        assert refused.value.reason == MODELS_NOT_LOADED
    finally:
        live.shutdown()


def test_only_local_processing_reads_the_unblurred_live_frame() -> None:
    """The original live frame may be used by local processing only. Any other module —
    in particular the assistant and its vision-model providers — must use
    `latest_blurred_frame()`. This scan fails as soon as new code reaches for the original."""
    app_dir = REPO_ROOT / "backend" / "app"
    allowed = {
        app_dir / "streaming" / "manager.py",  # defines both accessors
        app_dir / "workers" / "sampler.py",  # feeds the storage pipeline (which blurs)
    }
    original = re.compile(r"\.latest_frame\(|\.grabber\.latest\b")
    offenders = [
        str(path.relative_to(app_dir))
        for path in app_dir.rglob("*.py")
        if path not in allowed and original.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
    for folder in ("assistant", "retrieval", "api"):
        for path in (app_dir / folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            assert not original.search(text), f"{path.name} must use latest_blurred_frame()"
