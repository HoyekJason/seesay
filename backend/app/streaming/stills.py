"""Still pictures as a video track.

The phone app runs in Expo Go, which cannot load a native WebRTC module, so it cannot publish
a WebRTC track. Instead it takes still pictures and sends each JPEG over `WS /ws/publish`.
`StillFrameTrack` turns those pictures into an ordinary `MediaStreamTrack`: the existing
MediaRelay, `LatestFrameGrabber`, viewer tracks and the dashboard's WebRTC viewer all work
unchanged — they simply see a low-frame-rate video.

Nothing is written to disk: each picture lives in memory until the next one replaces it.
"""

import asyncio
import time
from collections import OrderedDict
from datetime import datetime
from fractions import Fraction

import cv2
import numpy as np
from aiortc.mediastreams import MediaStreamError, MediaStreamTrack
from av import VideoFrame

JPEG_MAGIC = b"\xff\xd8\xff"
VIDEO_CLOCK_RATE = 90_000
VIDEO_TIME_BASE = Fraction(1, VIDEO_CLOCK_RATE)


class StillDecodeError(ValueError):
    """The bytes are not a JPEG that can be decoded."""


def decode_still(jpeg: bytes, max_side: int) -> VideoFrame:
    """JPEG -> BGR video frame. Blocking: call it in a worker thread.

    - The EXIF orientation is applied (phones store rotated pictures with an orientation tag).
    - Pictures larger than `max_side` (long side) are scaled down, so one huge photo cannot
      load the pipeline.
    - Width and height are made even (needed for the viewers' yuv420p encoding).
    """
    if not jpeg.startswith(JPEG_MAGIC):
        raise StillDecodeError("not a JPEG")
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)  # honours EXIF
    if image is None or image.size == 0:
        raise StillDecodeError("JPEG cannot be decoded")
    height, width = image.shape[:2]
    scale = min(1.0, max_side / max(width, height))
    new_w = max(2, int(width * scale) // 2 * 2)
    new_h = max(2, int(height * scale) // 2 * 2)
    if (new_w, new_h) != (width, height):
        interpolation = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
        image = cv2.resize(image, (new_w, new_h), interpolation=interpolation)
    return VideoFrame.from_ndarray(np.ascontiguousarray(image), format="bgr24")


class StillFrameTrack(MediaStreamTrack):
    """A video track fed by `push()`. `recv()` waits for the next picture; if the consumer is
    slower than the phone, the older picture is dropped (always the newest one is delivered)."""

    kind = "video"
    _REMEMBER = 8  # capture times kept for the most recent frames

    def __init__(self) -> None:
        super().__init__()
        self._queue: asyncio.Queue[VideoFrame | None] = asyncio.Queue(maxsize=1)
        self._start = time.monotonic()
        # id(frame) -> (frame, capture time). Holding the frame keeps its id unique.
        self._captured: OrderedDict[int, tuple[VideoFrame, datetime]] = OrderedDict()
        self.frames_pushed = 0

    def push(self, frame: VideoFrame, captured_at: datetime) -> None:
        frame.pts = int((time.monotonic() - self._start) * VIDEO_CLOCK_RATE)
        frame.time_base = VIDEO_TIME_BASE
        self._captured[id(frame)] = (frame, captured_at)
        while len(self._captured) > self._REMEMBER:
            self._captured.popitem(last=False)
        self._offer(frame)
        self.frames_pushed += 1

    def captured_at(self, frame: VideoFrame) -> datetime | None:
        """When the phone took this picture (server clock), if it came from this track."""
        entry = self._captured.get(id(frame))
        return entry[1] if entry is not None and entry[0] is frame else None

    def _offer(self, item: VideoFrame | None) -> None:
        if self._queue.full():
            self._queue.get_nowait()  # drop the older, undelivered picture
        self._queue.put_nowait(item)

    async def recv(self) -> VideoFrame:
        if self.readyState != "live":
            raise MediaStreamError
        frame = await self._queue.get()
        if frame is None:
            raise MediaStreamError
        return frame

    def stop(self) -> None:
        super().stop()
        self._offer(None)  # wake a waiting recv()
