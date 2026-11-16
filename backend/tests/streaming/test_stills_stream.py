"""Still-picture publisher inside the StreamManager: viewers over WebRTC, stall and minute
events, capture time and age."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import Settings
from app.core.events import EventBus
from app.processing.loader import Detectors
from app.streaming import manager as manager_module
from app.streaming.manager import StreamManager
from app.streaming.stills import decode_still
from tests.processing.helpers import FakeFaces, FakePersons, sharp_image, to_jpeg
from tests.streaming.helpers import Watcher, wait_until

pytestmark = pytest.mark.anyio

JPEG = to_jpeg(sharp_image(1280, 720))


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def bus() -> EventBus:
    return EventBus()


@pytest.fixture
async def manager(bus: EventBus, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[StreamManager]:
    monkeypatch.setattr(manager_module, "WATCH_INTERVAL_S", 0.05)
    settings = Settings(
        _env_file=None, stream_stats_interval_s=0.5, viewer_fps=15, stream_stall_seconds=0.4
    )
    # Viewers only get pictures that passed the live privacy filter, so it needs detectors.
    detectors = Detectors(faces=FakeFaces([]), persons=FakePersons([]), recheck=FakeFaces([]))
    m = StreamManager(settings, bus, detectors)
    m.start()
    yield m
    await m.shutdown()


def push(manager: StreamManager, publisher, age_ms: int = 30) -> None:
    captured = datetime.now(UTC) - timedelta(milliseconds=age_ms)
    manager.push_still(publisher, decode_still(JPEG, 1920), len(JPEG), captured)


async def collect(queue, wanted: str, limit_s: float = 5.0) -> dict:
    import asyncio

    async with asyncio.timeout(limit_s):
        while True:
            event = await queue.get()
            if event["type"] == wanted:
                return event


async def test_a_webrtc_viewer_receives_the_still_pictures(manager: StreamManager) -> None:
    publisher = await manager.publish_stills(uuid.uuid4())
    watcher = Watcher()
    await watcher.connect(manager)
    try:
        sent = 0

        def keep_pushing() -> bool:
            nonlocal sent
            push(manager, publisher)
            sent += 1
            return len(watcher.sizes) >= 3

        await wait_until(keep_pushing, what="3 frames at the WebRTC viewer")
        assert set(watcher.sizes) == {(640, 360)}  # viewer copy, downscaled as before
        latest = manager.latest_frame()
        assert latest is not None and (latest.frame.width, latest.frame.height) == (1280, 720)
    finally:
        await watcher.close()


async def test_capture_time_and_age_are_exposed(manager: StreamManager) -> None:
    publisher = await manager.publish_stills(uuid.uuid4())
    push(manager, publisher, age_ms=250)
    await wait_until(lambda: manager.latest_frame() is not None, what="first frame")
    latest = manager.latest_frame()
    assert latest is not None and latest.captured_at is not None
    transit = (latest.received_at - latest.captured_at).total_seconds()
    assert 0.2 < transit < 1.0
    assert latest.capture_time == latest.captured_at
    assert latest.age_s() >= transit  # age counts from the capture, not from the arrival
    assert latest.age_s(latest.received_monotonic + 10) == pytest.approx(10 + transit, abs=0.01)


async def test_stall_and_resume_events(manager: StreamManager, bus: EventBus) -> None:
    async with bus.subscribe() as queue:
        session = uuid.uuid4()
        publisher = await manager.publish_stills(session)
        push(manager, publisher)
        await wait_until(lambda: manager.latest_frame() is not None, what="first frame")

        stalled = await collect(queue, "stream.stalled")  # no frame for 0.4 s
        assert stalled["session_id"] == str(session) and stalled["had_frames"] is True
        assert stalled["seconds"] >= 0.4
        assert manager.snapshot()["stalled"] is True

        push(manager, publisher)
        assert (await collect(queue, "stream.resumed"))["session_id"] == str(session)
        assert manager.snapshot()["stalled"] is False


async def test_stall_is_reported_when_the_first_frame_never_arrives(
    manager: StreamManager, bus: EventBus
) -> None:
    async with bus.subscribe() as queue:
        await manager.publish_stills(uuid.uuid4())
        stalled = await collect(queue, "stream.stalled")
        assert stalled["had_frames"] is False


async def test_minute_summary_reports_rate_and_jpeg_size(
    manager: StreamManager, bus: EventBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager_module, "MINUTE_S", 0.5)
    async with bus.subscribe() as queue:
        publisher = await manager.publish_stills(uuid.uuid4())
        for _ in range(4):
            push(manager, publisher)
        first = await collect(queue, "stream.minute")
        assert first["minute"] == 1 and first["frames"] == 4
        assert first["jpeg_bytes"] == len(JPEG)
        assert first["fps"] > 0 and (first["width"], first["height"]) == (1280, 720)
        second = await collect(queue, "stream.minute")
        assert second["minute"] == 2 and second["frames"] == 0 and second["jpeg_bytes"] is None


async def test_pushing_after_close_is_ignored(manager: StreamManager) -> None:
    publisher = await manager.publish_stills(uuid.uuid4())
    await manager.close_publisher(publisher, "closed")
    push(manager, publisher)  # must not raise
    assert manager.snapshot()["live"] is False
