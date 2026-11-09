"""Loopback signaling tests: aiortc on both sides over real UDP on this machine.

offer -> frames reach a watcher (downscaled), the grabber keeps full resolution, a new offer
replaces the publisher without breaking viewers, several viewers, and clean shutdown.
"""

import uuid
from collections.abc import AsyncIterator

import pytest

from app.core.config import Settings
from app.core.events import EventBus
from app.streaming.manager import StreamManager
from tests.streaming.helpers import SyntheticVideoTrack, Watcher, connect_publisher, wait_until

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def bus() -> EventBus:
    return EventBus()


@pytest.fixture
async def manager(bus: EventBus) -> AsyncIterator[StreamManager]:
    settings = Settings(_env_file=None, stream_stats_interval_s=0.5, viewer_fps=15)
    m = StreamManager(settings, bus)
    m.start()
    yield m
    await m.shutdown()


async def test_watcher_receives_downscaled_frames(manager: StreamManager) -> None:
    session_id = uuid.uuid4()
    publisher = await connect_publisher(manager, session_id, SyntheticVideoTrack(1280, 720))
    watcher = Watcher()
    await watcher.connect(manager)
    try:
        await wait_until(lambda: len(watcher.sizes) >= 10, what="10 frames at the watcher")
        assert set(watcher.sizes) == {(640, 360)}  # viewer copy: long side <= 640

        latest = manager.latest_frame()
        assert latest is not None
        assert (latest.frame.width, latest.frame.height) == (1280, 720)  # full resolution kept
        assert manager.publisher_session_id == session_id
    finally:
        await watcher.close()
        await publisher.close()


async def test_portrait_source_keeps_aspect(manager: StreamManager) -> None:
    publisher = await connect_publisher(manager, uuid.uuid4(), SyntheticVideoTrack(720, 1280))
    watcher = Watcher()
    await watcher.connect(manager)
    try:
        await wait_until(lambda: len(watcher.sizes) >= 5, what="5 frames")
        assert set(watcher.sizes) == {(360, 640)}
    finally:
        await watcher.close()
        await publisher.close()


async def test_new_offer_replaces_publisher_and_viewer_keeps_receiving(
    manager: StreamManager,
) -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    pub1 = await connect_publisher(manager, first, SyntheticVideoTrack())
    watcher = Watcher()
    await watcher.connect(manager)
    try:
        await wait_until(lambda: len(watcher.sizes) >= 5, what="frames from publisher 1")

        pub2 = await connect_publisher(manager, second, SyntheticVideoTrack())
        assert manager.publisher_session_id == second
        await pub1.close()  # from now on, frames can only come from publisher 2

        count = len(watcher.sizes)
        await wait_until(lambda: len(watcher.sizes) >= count + 10, what="frames from publisher 2")
        assert manager.viewer_count == 1  # same viewer connection, no reconnect needed
        await pub2.close()
    finally:
        await watcher.close()


async def test_viewer_waits_for_publisher_then_resumes(manager: StreamManager) -> None:
    watcher = Watcher()
    await watcher.connect(manager)  # nobody is publishing yet
    try:
        pub = await connect_publisher(manager, uuid.uuid4(), SyntheticVideoTrack())
        await wait_until(lambda: len(watcher.sizes) >= 5, what="frames after publisher arrives")
        await pub.close()
        await wait_until(lambda: manager.publisher_session_id is None, what="publisher cleanup")

        pub = await connect_publisher(manager, uuid.uuid4(), SyntheticVideoTrack())
        count = len(watcher.sizes)
        await wait_until(lambda: len(watcher.sizes) >= count + 5, what="frames after restart")
        await pub.close()
    finally:
        await watcher.close()


async def test_two_watchers_and_events(manager: StreamManager, bus: EventBus) -> None:
    async with bus.subscribe() as queue:
        pub = await connect_publisher(manager, uuid.uuid4(), SyntheticVideoTrack())
        w1, w2 = Watcher(), Watcher()
        await w1.connect(manager)
        await w2.connect(manager)
        try:
            await wait_until(
                lambda: len(w1.sizes) >= 10 and len(w2.sizes) >= 10, what="frames at both"
            )
            assert manager.viewer_count == 2
            await wait_until(lambda: queue.qsize() > 0)
            types = set()
            stats = []
            while not queue.empty():
                event = queue.get_nowait()
                types.add(event["type"])
                if event["type"] == "stream.stats":
                    stats.append(event)
            assert {"publisher.offered", "viewer.joined"} <= types
            await wait_until(
                lambda: any(e.get("fps", 0) > 0 for e in stats) or _drain_stats(queue, stats),
                what="a stream.stats event with fps > 0",
            )
        finally:
            await w1.close()
            await w2.close()
            await pub.close()


def _drain_stats(queue, stats: list) -> bool:
    while not queue.empty():
        event = queue.get_nowait()
        if event["type"] == "stream.stats":
            stats.append(event)
    return any(e.get("fps", 0) > 0 and e["width"] == 1280 for e in stats)


async def test_shutdown_closes_every_connection(bus: EventBus) -> None:
    manager = StreamManager(Settings(_env_file=None), bus)
    manager.start()
    pub = await connect_publisher(manager, uuid.uuid4(), SyntheticVideoTrack())
    watcher = Watcher()
    await watcher.connect(manager)
    await wait_until(lambda: len(watcher.sizes) >= 3, what="frames before shutdown")
    server_pcs = [manager._publisher.pc] + [v.pc for v in manager._viewers.values()]  # type: ignore[union-attr]

    await manager.shutdown()

    assert manager.publisher_session_id is None
    assert manager.viewer_count == 0
    assert all(pc.connectionState == "closed" for pc in server_pcs)
    await watcher.close()
    await pub.close()
