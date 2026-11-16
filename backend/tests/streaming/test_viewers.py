"""Dashboard viewers over real WebRTC (aiortc on both sides, real UDP on this machine), fed by a
still-picture publisher: aspect ratio, a new publisher taking over, a viewer that connects
before any publisher, several viewers, and clean shutdown."""

import uuid
from collections.abc import AsyncIterator

import pytest

from app.core.config import Settings
from app.core.events import EventBus
from app.processing.loader import Detectors
from app.streaming.manager import StreamManager
from tests.processing.helpers import FakeFaces, FakePersons
from tests.streaming.helpers import StillsFeeder, Watcher, wait_until

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def bus() -> EventBus:
    return EventBus()


def detectors() -> Detectors:
    # Viewers only get pictures that passed the live privacy filter, so it needs detectors.
    return Detectors(faces=FakeFaces([]), persons=FakePersons([]), recheck=FakeFaces([]))


@pytest.fixture
async def manager(bus: EventBus) -> AsyncIterator[StreamManager]:
    settings = Settings(_env_file=None, stream_stats_interval_s=0.5, viewer_fps=15)
    m = StreamManager(settings, bus, detectors())
    m.start()
    yield m
    await m.shutdown()


async def test_portrait_pictures_keep_their_aspect(manager: StreamManager) -> None:
    feeder = await StillsFeeder(manager, 720, 1280).start(uuid.uuid4())
    watcher = Watcher()
    await watcher.connect(manager)
    try:
        await wait_until(lambda: len(watcher.sizes) >= 5, what="5 frames")
        assert set(watcher.sizes) == {(360, 640)}
        latest = manager.latest_frame()
        assert latest is not None and (latest.frame.width, latest.frame.height) == (720, 1280)
    finally:
        await watcher.close()
        await feeder.close()


async def test_new_publisher_takes_over_and_the_viewer_keeps_receiving(
    manager: StreamManager,
) -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    feeder1 = await StillsFeeder(manager).start(first)
    watcher = Watcher()
    await watcher.connect(manager)
    try:
        await wait_until(lambda: len(watcher.sizes) >= 5, what="frames from publisher 1")

        feeder2 = await StillsFeeder(manager).start(second)
        assert manager.publisher_session_id == second
        assert feeder1.publisher.closed and feeder1.publisher.replaced
        await feeder1.close()  # from now on, frames can only come from publisher 2

        count = len(watcher.sizes)
        await wait_until(lambda: len(watcher.sizes) >= count + 10, what="frames from publisher 2")
        assert manager.viewer_count == 1  # same viewer connection, no reconnect needed
        await feeder2.close()
    finally:
        await watcher.close()


async def test_viewer_waits_for_a_publisher_then_resumes(manager: StreamManager) -> None:
    watcher = Watcher()
    await watcher.connect(manager)  # nobody is publishing yet
    try:
        feeder = await StillsFeeder(manager).start(uuid.uuid4())
        await wait_until(lambda: len(watcher.sizes) >= 5, what="frames after publisher arrives")
        await feeder.close()
        await wait_until(lambda: manager.publisher_session_id is None, what="publisher cleanup")

        feeder = await StillsFeeder(manager).start(uuid.uuid4())
        count = len(watcher.sizes)
        await wait_until(lambda: len(watcher.sizes) >= count + 5, what="frames after restart")
        await feeder.close()
    finally:
        await watcher.close()


async def test_two_watchers_and_events(manager: StreamManager, bus: EventBus) -> None:
    async with bus.subscribe() as queue:
        feeder = await StillsFeeder(manager).start(uuid.uuid4())
        w1, w2 = Watcher(), Watcher()
        await w1.connect(manager)
        await w2.connect(manager)
        try:
            await wait_until(
                lambda: len(w1.sizes) >= 10 and len(w2.sizes) >= 10, what="frames at both"
            )
            assert manager.viewer_count == 2
            seen: list[dict] = []

            def stats_with_rate() -> bool:
                while not queue.empty():
                    seen.append(queue.get_nowait())
                return any(
                    e["type"] == "stream.stats" and e.get("fps", 0) > 0 and e["width"] == 1280
                    for e in seen
                )

            await wait_until(stats_with_rate, what="a stream.stats event with fps > 0")
            assert {"publisher.offered", "viewer.joined"} <= {e["type"] for e in seen}
        finally:
            await w1.close()
            await w2.close()
            await feeder.close()


async def test_shutdown_closes_every_connection(bus: EventBus) -> None:
    manager = StreamManager(Settings(_env_file=None), bus, detectors())
    manager.start()
    feeder = await StillsFeeder(manager).start(uuid.uuid4())
    watcher = Watcher()
    await watcher.connect(manager)
    await wait_until(lambda: len(watcher.sizes) >= 3, what="frames before shutdown")
    viewer_pcs = [v.pc for v in manager._viewers.values()]

    await manager.shutdown()

    assert manager.publisher_session_id is None
    assert manager.viewer_count == 0
    assert feeder.publisher.closed
    assert all(pc.connectionState == "closed" for pc in viewer_pcs)
    await watcher.close()
    await feeder.close()
