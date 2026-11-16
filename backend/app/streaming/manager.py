"""StreamManager: owns every WebRTC peer connection of the live stream.

- One publisher (the phone) at a time, over either transport: still pictures on
  WS /ws/publish (`publish_stills`, the Expo Go app) or a WebRTC offer (`publish`). A new
  publisher replaces the old one cleanly: the new one becomes current first, then the old
  connection is closed.
- Any number of viewers (dashboard tabs). Each gets a ForwardingTrack that follows the current
  publisher, so viewers survive publisher changes.
- A LatestFrameGrabber per publisher keeps the newest full-resolution frame in memory. That
  ORIGINAL is for local processing only and never leaves the server.
- Still pictures are face-blurred (streaming/live_blur.py) before they reach any viewer:
  viewers subscribe to the publisher's blurred `view_track`, never to the original. If a
  picture cannot be blurred it is withheld and `privacy.unavailable` is published.
  `latest_blurred_frame()` is the only frame that may be sent to a vision model.
- Stream events (publisher/viewer changes, fps and resolution every few seconds) go to the bus,
  plus `stream.stalled` / `stream.resumed` when frames stop for STREAM_STALL_SECONDS, and for
  still pictures a `stream.minute` summary (frames per second, mean JPEG size) every minute.

Peer connections are closed on "failed"/"closed", after PEER_DISCONNECT_TIMEOUT_S stuck in
"disconnected", and on app shutdown. Nothing here blocks the event loop: aiortc decodes and
encodes in its own threads, and ForwardingTrack scales frames in a worker thread.
"""

import asyncio
import contextlib
import logging
import time
import uuid
from collections import deque
from collections.abc import Coroutine
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaRelay
from aiortc.mediastreams import MediaStreamTrack
from av import VideoFrame

from app.core.config import Settings
from app.core.events import EventBus
from app.processing.faces import FrameDetections
from app.processing.loader import Detectors
from app.streaming.grabber import LatestFrame, LatestFrameGrabber
from app.streaming.live_blur import LivePrivacyFilter, PrivacyFilterError
from app.streaming.stills import StillFrameTrack
from app.streaming.tracks import ForwardingTrack

logger = logging.getLogger(__name__)

MINUTE_S = 60.0  # length of one `stream.minute` summary
WATCH_INTERVAL_S = 0.5  # how often stalls and minute boundaries are checked
STILLS_FPS_WINDOW_S = 5.0  # still pictures arrive slowly: measure fps over a longer window
BLUR_SAMPLES = 240  # live-blur timings kept for the median / p95 in the snapshot


class NoVideoTrackError(ValueError):
    """The publisher's offer contains no video track."""


@dataclass(eq=False)
class Publisher:
    session_id: UUID
    track: MediaStreamTrack
    relay: MediaRelay
    grabber: LatestFrameGrabber
    pc: RTCPeerConnection | None = None  # WebRTC publisher; None for still pictures
    transport: str = "webrtc"  # "webrtc" | "websocket"
    started: float = field(default_factory=time.monotonic)
    closed: bool = False
    replaced: bool = False  # closed because a newer publisher took over
    done: asyncio.Event = field(default_factory=asyncio.Event)  # set when closed
    stalled: bool = False
    # Still pictures only: recent JPEG sizes (time, bytes) and the running minute summary.
    recent_bytes: deque[tuple[float, int]] = field(default_factory=deque)
    minute_index: int = 0
    minute_started: float = field(default_factory=time.monotonic)
    minute_frames: int = 0
    minute_bytes: int = 0
    # Still pictures only: the face-blurred copy of the stream. Viewers get THIS track.
    view_track: StillFrameTrack | None = None
    pending_view: tuple[VideoFrame, datetime] | None = None  # newest picture not yet blurred
    # Newest ORIGINAL picture the live filter has analysed, with the boxes found in it.
    latest_detected: tuple[LatestFrame, FrameDetections] | None = None
    view_task: asyncio.Task[None] | None = None
    latest_view: LatestFrame | None = None  # newest blurred picture
    privacy_reason: str | None = None  # why pictures are withheld; None = filter working
    frames_withheld: int = 0
    blur_ms: deque[float] = field(default_factory=lambda: deque(maxlen=BLUR_SAMPLES))
    view_delay_ms: deque[float] = field(default_factory=lambda: deque(maxlen=BLUR_SAMPLES))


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
    def __init__(
        self, settings: Settings, bus: EventBus, detectors: Detectors | None = None
    ) -> None:
        self._settings = settings
        self._bus = bus
        # Without detectors every live picture is withheld (fail closed).
        self._privacy = LivePrivacyFilter(settings, detectors)
        self._publisher: Publisher | None = None
        self._viewers: dict[str, Viewer] = {}
        self._generation = 0
        self._changed = asyncio.Event()
        self._background = _Background()
        self._stats_task: asyncio.Task[None] | None = None
        self._watch_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        if self._stats_task is None:
            self._stats_task = asyncio.create_task(self._stats_loop(), name="stream-stats")
        if self._watch_task is None:
            self._watch_task = asyncio.create_task(self._watch_loop(), name="stream-watch")

    async def shutdown(self) -> None:
        for name in ("_stats_task", "_watch_task"):
            task: asyncio.Task[None] | None = getattr(self, name)
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                setattr(self, name, None)
        self._privacy.shutdown()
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
        """Newest ORIGINAL (unblurred) frame of the current publisher. For local processing on
        this server only — quality, OCR, objects, embedding, the storage pipeline. It must
        never be shown to a viewer or sent to a vision model: use `latest_blurred_frame`."""
        return self._publisher.grabber.latest if self._publisher else None

    def latest_detected_frame(self) -> tuple[LatestFrame, FrameDetections] | None:
        """Newest ORIGINAL picture the live privacy filter has already analysed, together with
        the face and person boxes found in that exact picture. Lets the storage pipeline reuse
        the detection instead of running it again. Local processing only (it is the original).
        None when there is no stream or the filter has produced nothing yet."""
        pub = self._publisher
        if pub is None or pub.privacy_reason is not None:
            return None
        return pub.latest_detected

    def latest_blurred_frame(self) -> LatestFrame | None:
        """Newest face-blurred live picture: the ONLY live frame that may leave the server
        (vision models such as Gemini or Ollama, viewers). None when there is no stream or
        the privacy filter is unavailable — callers must then answer without a live frame."""
        pub = self._publisher
        if pub is None or pub.privacy_reason is not None:
            return None
        return pub.latest_view

    def snapshot(self) -> dict:
        pub = self._publisher
        stats = pub.grabber.stats() if pub else None
        latest = pub.grabber.latest if pub else None
        return {
            "live": pub is not None,
            "session_id": str(pub.session_id) if pub else None,
            "transport": pub.transport if pub else None,
            "publisher_state": (pub.pc.connectionState if pub.pc else "connected") if pub else None,
            "fps": stats.fps if stats else 0.0,
            "width": stats.width if stats else None,
            "height": stats.height if stats else None,
            "frames_total": stats.frames_total if stats else 0,
            # still pictures: mean JPEG size over the fps window; None for WebRTC publishers
            "jpeg_bytes": self._recent_jpeg_bytes(pub) if pub else None,
            # seconds since the newest frame was captured; None before the first frame
            "last_frame_age_s": round(latest.age_s(), 1) if latest else None,
            "stalled": pub.stalled if pub else False,
            # live privacy filter (still pictures): "ok" | "unavailable"; None otherwise
            "privacy_filter": self._privacy_state(pub),
            "privacy_reason": pub.privacy_reason if pub else None,
            "frames_withheld": pub.frames_withheld if pub else 0,
            "live_blur_ms_median": _percentile(pub.blur_ms, 0.5) if pub else None,
            "live_blur_ms_p95": _percentile(pub.blur_ms, 0.95) if pub else None,
            # capture on the phone -> blurred picture ready for the viewers
            "view_delay_ms_median": _percentile(pub.view_delay_ms, 0.5) if pub else None,
            "view_delay_ms_p95": _percentile(pub.view_delay_ms, 0.95) if pub else None,
            "viewers": self.viewer_count,
        }

    @staticmethod
    def _privacy_state(pub: Publisher | None) -> str | None:
        if pub is None or pub.view_track is None:
            return None
        return "unavailable" if pub.privacy_reason is not None else "ok"

    @staticmethod
    def _recent_jpeg_bytes(pub: Publisher) -> int | None:
        cutoff = time.monotonic() - STILLS_FPS_WINDOW_S
        while pub.recent_bytes and pub.recent_bytes[0][0] < cutoff:
            pub.recent_bytes.popleft()
        if not pub.recent_bytes:
            return None
        return round(sum(size for _, size in pub.recent_bytes) / len(pub.recent_bytes))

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
            old.replaced = True
            await self._close_publisher(old, "replaced")
        self._bus.publish("publisher.offered", session_id=str(session_id), replaced=old is not None)
        logger.info("publisher offered: session=%s replaced=%s", session_id, old is not None)
        assert pc.localDescription is not None
        return pc.localDescription

    async def publish_stills(self, session_id: UUID) -> Publisher:
        """Start a still-picture publisher (WS /ws/publish). Its pictures are pushed with
        `push_still` into a video track that feeds the same relay as a WebRTC publisher."""
        track = StillFrameTrack()
        relay = MediaRelay()
        grabber = LatestFrameGrabber(
            relay.subscribe(track, buffered=False),
            fps_window_s=max(self._settings.stream_stats_interval_s, STILLS_FPS_WINDOW_S),
            captured_at=track.captured_at,
        )
        pub = Publisher(
            session_id=session_id,
            track=track,
            relay=relay,
            grabber=grabber,
            transport="websocket",
            view_track=StillFrameTrack(),
        )
        old = self._publisher
        self._set_publisher(pub)
        grabber.start()
        if old is not None:
            old.replaced = True
            await self._close_publisher(old, "replaced")
        self._bus.publish(
            "publisher.offered",
            session_id=str(session_id),
            replaced=old is not None,
            transport="websocket",
        )
        self._bus.publish("publisher.connected", session_id=str(session_id))
        logger.info("still publisher: session=%s replaced=%s", session_id, old is not None)
        return pub

    def push_still(
        self, pub: Publisher, frame: VideoFrame, jpeg_bytes: int, captured_at: datetime
    ) -> None:
        """One decoded picture from the phone. Ignored once the publisher is closed."""
        if pub.closed or not isinstance(pub.track, StillFrameTrack):
            return
        pub.track.push(frame, captured_at)  # original: grabber and pipeline only
        pub.recent_bytes.append((time.monotonic(), jpeg_bytes))
        pub.minute_frames += 1
        pub.minute_bytes += jpeg_bytes
        # The copy for viewers is blurred first. Only the newest picture waits: if the filter
        # is slower than the phone, older pictures are skipped, never queued.
        pub.pending_view = (frame, captured_at)
        if pub.view_task is None or pub.view_task.done():
            pub.view_task = asyncio.create_task(self._blur_pending(pub), name="live-blur")

    async def _blur_pending(self, pub: Publisher) -> None:
        loop = asyncio.get_running_loop()
        while pub.pending_view is not None and not pub.closed and pub.view_track is not None:
            frame, captured_at = pub.pending_view
            pub.pending_view = None
            started = time.perf_counter()
            try:
                received = datetime.now(captured_at.tzinfo)
                received_monotonic = time.monotonic()
                blurred, _regions, found = await loop.run_in_executor(
                    self._privacy.executor, self._privacy.blur, frame
                )
            except PrivacyFilterError as exc:
                self._withhold(pub, exc.reason)
                continue
            except RuntimeError:  # executor shut down while the app stops
                return
            if pub.closed:
                return
            pub.blur_ms.append((time.perf_counter() - started) * 1000)
            now = datetime.now(captured_at.tzinfo)
            pub.view_delay_ms.append(max(0.0, (now - captured_at).total_seconds() * 1000))
            pub.view_track.push(blurred, captured_at)
            pub.latest_view = LatestFrame(blurred, now, time.monotonic(), captured_at)
            # The boxes belong to exactly this original frame object: kept together.
            pub.latest_detected = (
                LatestFrame(frame, received, received_monotonic, captured_at),
                found,
            )
            if pub.privacy_reason is not None:
                pub.privacy_reason = None
                self._bus.publish("privacy.restored", session_id=str(pub.session_id))
                logger.info("privacy filter working again")

    def _withhold(self, pub: Publisher, reason: str) -> None:
        """A picture could not be blurred: it is NOT shown. One event per change of reason."""
        pub.frames_withheld += 1
        if pub.privacy_reason != reason:
            pub.privacy_reason = reason
            self._bus.publish("privacy.unavailable", session_id=str(pub.session_id), reason=reason)
            logger.warning("privacy filter unavailable (%s): live pictures withheld", reason)

    async def close_publisher(self, pub: Publisher, reason: str) -> None:
        await self._close_publisher(pub, reason)

    def _set_publisher(self, pub: Publisher | None) -> None:
        self._publisher = pub
        self._generation += 1
        self._changed.set()
        self._changed = asyncio.Event()

    async def _close_publisher(self, pub: Publisher, reason: str) -> None:
        if pub.closed:
            return
        pub.closed = True
        pub.done.set()
        if self._publisher is pub:
            self._set_publisher(None)
        await pub.grabber.stop()
        if pub.pc is not None:
            await pub.pc.close()
        else:
            pub.track.stop()  # ends the relay's reader of the still-picture track
            if pub.view_track is not None:
                pub.view_track.stop()
            if pub.view_task is not None:
                pub.view_task.cancel()
        self._bus.publish("publisher.disconnected", session_id=str(pub.session_id), reason=reason)
        logger.info("publisher closed: session=%s reason=%s", pub.session_id, reason)

    async def subscribe_source(self, session_id: UUID | None) -> tuple[MediaStreamTrack, int]:
        """For ForwardingTrack: wait for a live publisher (optionally of one session) and return
        an unbuffered relay subscription to it plus the generation it belongs to."""
        while True:
            pub = self._publisher
            if pub is not None and (session_id is None or pub.session_id == session_id):
                # Still pictures: viewers get the face-blurred track, never the original.
                source = pub.view_track if pub.view_track is not None else pub.track
                return pub.relay.subscribe(source, buffered=False), self._generation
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

    async def _watch_loop(self) -> None:
        while True:
            await asyncio.sleep(WATCH_INTERVAL_S)
            pub = self._publisher
            if pub is not None:
                self._check_stall(pub)
                self._check_minute(pub)

    def _check_stall(self, pub: Publisher) -> None:
        """`stream.stalled` once when no frame has arrived for STREAM_STALL_SECONDS (also when
        the first frame never comes), `stream.resumed` when frames are back."""
        latest = pub.grabber.latest
        idle = time.monotonic() - (latest.received_monotonic if latest else pub.started)
        if idle >= self._settings.stream_stall_seconds:
            if not pub.stalled:
                pub.stalled = True
                self._bus.publish(
                    "stream.stalled",
                    session_id=str(pub.session_id),
                    seconds=round(idle, 1),
                    had_frames=latest is not None,
                )
                logger.warning("stream stalled: no frame for %.1f s", idle)
        elif pub.stalled:
            pub.stalled = False
            self._bus.publish("stream.resumed", session_id=str(pub.session_id))
            logger.info("stream resumed")

    def _check_minute(self, pub: Publisher) -> None:
        """Per-minute summary of a still-picture stream, for the frame-rate / JPEG-size
        measurements (first minute against last minute of a long run)."""
        now = time.monotonic()
        if pub.transport != "websocket" or now - pub.minute_started < MINUTE_S:
            return
        elapsed = now - pub.minute_started
        pub.minute_index += 1
        stats = pub.grabber.stats()
        mean = round(pub.minute_bytes / pub.minute_frames) if pub.minute_frames else None
        fps = round(pub.minute_frames / elapsed, 2)
        self._bus.publish(
            "stream.minute",
            session_id=str(pub.session_id),
            minute=pub.minute_index,
            frames=pub.minute_frames,
            fps=fps,
            jpeg_bytes=mean,
            width=stats.width,
            height=stats.height,
        )
        logger.info(
            "stream minute %d: %d frames, %.2f fps, mean JPEG %s bytes, %sx%s",
            pub.minute_index,
            pub.minute_frames,
            fps,
            mean,
            stats.width,
            stats.height,
        )
        pub.minute_started, pub.minute_frames, pub.minute_bytes = now, 0, 0


def _percentile(values: deque[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))], 1)
