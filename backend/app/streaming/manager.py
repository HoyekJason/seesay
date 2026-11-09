"""StreamManager: owns every WebRTC peer connection of the live stream.

- One publisher (the phone) at a time. A new offer replaces the old publisher cleanly: the new
  one becomes current first, then the old connection is closed.
- Any number of viewers (dashboard tabs). Each gets a ForwardingTrack that follows the current
  publisher, so viewers survive publisher changes.
- A LatestFrameGrabber per publisher keeps the newest full-resolution frame in memory.
- Stream events (publisher/viewer changes, fps and resolution every few seconds) go to the bus.

Peer connections are closed on "failed"/"closed", after PEER_DISCONNECT_TIMEOUT_S stuck in
"disconnected", and on app shutdown. Nothing here blocks the event loop: aiortc decodes and
encodes in its own threads, and ForwardingTrack scales frames in a worker thread.
"""

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Coroutine
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaRelay
from aiortc.mediastreams import MediaStreamTrack

from app.core.config import Settings
from app.core.events import EventBus
from app.streaming.grabber import LatestFrame, LatestFrameGrabber
from app.streaming.tracks import ForwardingTrack

logger = logging.getLogger(__name__)


class NoVideoTrackError(ValueError):
    """The publisher's offer contains no video track."""


@dataclass(eq=False)
class Publisher:
    session_id: UUID
    pc: RTCPeerConnection
    track: MediaStreamTrack
    relay: MediaRelay
    grabber: LatestFrameGrabber
    closed: bool = False


@dataclass(eq=False)
class Viewer:
    id: str
    pc: RTCPeerConnection
    track: ForwardingTrack
    session_id: UUID | None
    closed: bool = False


@dataclass
class _Background:
    tasks: set[asyncio.Task[None]] = field(default_factory=set)

    def spawn(self, coro: Coroutine[Any, Any, None], name: str) -> None:
        task = asyncio.create_task(coro, name=name)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def cancel_all(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        for task in list(self.tasks):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task


class StreamManager:
    def __init__(self, settings: Settings, bus: EventBus) -> None:
        self._settings = settings
        self._bus = bus
        self._publisher: Publisher | None = None
        self._viewers: dict[str, Viewer] = {}
        self._generation = 0
        self._changed = asyncio.Event()
        self._background = _Background()
        self._stats_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        if self._stats_task is None:
            self._stats_task = asyncio.create_task(self._stats_loop(), name="stream-stats")

    async def shutdown(self) -> None:
        if self._stats_task is not None:
            self._stats_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._stats_task
            self._stats_task = None
        for viewer in list(self._viewers.values()):
            await self._close_viewer(viewer, "shutdown")
        if self._publisher is not None:
            await self._close_publisher(self._publisher, "shutdown")
        await self._background.cancel_all()

    # ------------------------------------------------------------------ read-only state

    @property
    def generation(self) -> int:
        """Incremented whenever the current publisher changes (set, replaced or cleared)."""
        return self._generation

    @property
    def viewer_count(self) -> int:
        return len(self._viewers)

    @property
    def publisher_session_id(self) -> UUID | None:
        return self._publisher.session_id if self._publisher else None

    def latest_frame(self) -> LatestFrame | None:
        """Newest full-resolution frame of the current publisher (for "now" questions)."""
        return self._publisher.grabber.latest if self._publisher else None

    def snapshot(self) -> dict:
        pub = self._publisher
        stats = pub.grabber.stats() if pub else None
        return {
            "live": pub is not None,
            "session_id": str(pub.session_id) if pub else None,
            "publisher_state": pub.pc.connectionState if pub else None,
            "fps": stats.fps if stats else 0.0,
            "width": stats.width if stats else None,
            "height": stats.height if stats else None,
            "frames_total": stats.frames_total if stats else 0,
            "viewers": self.viewer_count,
        }

    # ------------------------------------------------------------------ publisher

    async def publish(
        self, session_id: UUID, offer: RTCSessionDescription
    ) -> RTCSessionDescription:
        pc = self._new_peer_connection()
        video: asyncio.Future[MediaStreamTrack] = asyncio.get_running_loop().create_future()

        @pc.on("track")
        def on_track(track: MediaStreamTrack) -> None:
            if track.kind == "video" and not video.done():
                video.set_result(track)

        try:
            await pc.setRemoteDescription(offer)
            if not video.done():
                raise NoVideoTrackError("offer has no video track")
            track = video.result()
            await pc.setLocalDescription(await pc.createAnswer())  # waits for ICE gathering
        except BaseException:
            await pc.close()
            raise

        relay = MediaRelay()
        grabber = LatestFrameGrabber(
            relay.subscribe(track, buffered=False),
            fps_window_s=self._settings.stream_stats_interval_s,
        )
        pub = Publisher(session_id=session_id, pc=pc, track=track, relay=relay, grabber=grabber)

        @pc.on("connectionstatechange")
        async def on_state() -> None:
            await self._on_peer_state(pc, publisher=pub)

        # Switch to the new publisher first, then close the old one.
        old = self._publisher
        self._set_publisher(pub)
        grabber.start()
        if old is not None:
            await self._close_publisher(old, "replaced")
        self._bus.publish("publisher.offered", session_id=str(session_id), replaced=old is not None)
        logger.info("publisher offered: session=%s replaced=%s", session_id, old is not None)
        assert pc.localDescription is not None
        return pc.localDescription

    def _set_publisher(self, pub: Publisher | None) -> None:
        self._publisher = pub
        self._generation += 1
        self._changed.set()
        self._changed = asyncio.Event()

    async def _close_publisher(self, pub: Publisher, reason: str) -> None:
        if pub.closed:
            return
        pub.closed = True
        if self._publisher is pub:
            self._set_publisher(None)
        await pub.grabber.stop()
        await pub.pc.close()
        self._bus.publish("publisher.disconnected", session_id=str(pub.session_id), reason=reason)
        logger.info("publisher closed: session=%s reason=%s", pub.session_id, reason)

    async def subscribe_source(self, session_id: UUID | None) -> tuple[MediaStreamTrack, int]:
        """For ForwardingTrack: wait for a live publisher (optionally of one session) and return
        an unbuffered relay subscription to it plus the generation it belongs to."""
        while True:
            pub = self._publisher
            if pub is not None and (session_id is None or pub.session_id == session_id):
                return pub.relay.subscribe(pub.track, buffered=False), self._generation
            await self._changed.wait()

    # ------------------------------------------------------------------ viewers

    async def watch(
        self, offer: RTCSessionDescription, session_id: UUID | None = None
    ) -> RTCSessionDescription:
        pc = self._new_peer_connection()
        track = ForwardingTrack(
            self,
            max_side=self._settings.viewer_max_width,
            fps=self._settings.viewer_fps,
            session_id=session_id,
        )
        viewer = Viewer(id=uuid.uuid4().hex[:8], pc=pc, track=track, session_id=session_id)

        @pc.on("connectionstatechange")
        async def on_state() -> None:
            await self._on_peer_state(pc, viewer=viewer)

        try:
            await pc.setRemoteDescription(offer)
            pc.addTrack(track)  # fills the browser's recvonly video transceiver
            await pc.setLocalDescription(await pc.createAnswer())
        except BaseException:
            track.stop()
            await pc.close()
            raise

        self._viewers[viewer.id] = viewer
        self._bus.publish("viewer.joined", viewer_id=viewer.id, viewers=self.viewer_count)
        logger.info("viewer joined: %s (total %d)", viewer.id, self.viewer_count)
        assert pc.localDescription is not None
        return pc.localDescription

    async def _close_viewer(self, viewer: Viewer, reason: str) -> None:
        if viewer.closed:
            return
        viewer.closed = True
        self._viewers.pop(viewer.id, None)
        viewer.track.stop()
        await viewer.pc.close()
        self._bus.publish(
            "viewer.left", viewer_id=viewer.id, reason=reason, viewers=self.viewer_count
        )
        logger.info("viewer left: %s reason=%s (total %d)", viewer.id, reason, self.viewer_count)

    # ------------------------------------------------------------------ shared

    def _new_peer_connection(self) -> RTCPeerConnection:
        # Always pass a list: with iceServers=None aiortc would add a public STUN server.
        servers = [RTCIceServer(**s.model_dump()) for s in self._settings.ice_servers]
        return RTCPeerConnection(RTCConfiguration(iceServers=servers))

    async def _on_peer_state(
        self,
        pc: RTCPeerConnection,
        *,
        publisher: Publisher | None = None,
        viewer: Viewer | None = None,
    ) -> None:
        state = pc.connectionState
        if publisher is not None and state == "connected":
            self._bus.publish("publisher.connected", session_id=str(publisher.session_id))
        if state in ("failed", "closed"):
            await self._close_peer(publisher, viewer, state)
        elif state == "disconnected":
            self._background.spawn(
                self._close_if_still_disconnected(pc, publisher, viewer), "peer-disconnect-timer"
            )

    async def _close_if_still_disconnected(
        self, pc: RTCPeerConnection, publisher: Publisher | None, viewer: Viewer | None
    ) -> None:
        await asyncio.sleep(self._settings.peer_disconnect_timeout_s)
        if pc.connectionState == "disconnected":
            await self._close_peer(publisher, viewer, "disconnected")

    async def _close_peer(
        self, publisher: Publisher | None, viewer: Viewer | None, reason: str
    ) -> None:
        if publisher is not None:
            await self._close_publisher(publisher, reason)
        if viewer is not None:
            await self._close_viewer(viewer, reason)

    async def _stats_loop(self) -> None:
        while True:
            await asyncio.sleep(self._settings.stream_stats_interval_s)
            self._bus.publish("stream.stats", **self.snapshot())
