"""server_only sampling: frames of the live track go through the same pipeline as uploads."""

import asyncio
import time
import uuid
from datetime import UTC, datetime

import numpy as np
from av import VideoFrame

from app.processing.faces import Box
from app.streaming.grabber import LatestFrame
from app.workers.analysis import AnalysisQueue
from app.workers.sampler import ServerSampler, frame_to_bgr
from tests.processing.helpers import FakeFaces, from_jpeg, make_pipeline, sharp_image


class FakeStream:
    def __init__(self) -> None:
        self.publisher_session_id: uuid.UUID | None = uuid.uuid4()
        self._latest: LatestFrame | None = None
        self.detected = None
        self._pushes = 0

    def push(self, image_bgr: np.ndarray) -> None:
        # yuv420p like a decoded WebRTC frame
        frame = VideoFrame.from_ndarray(image_bgr, format="bgr24").reformat(format="yuv420p")
        self._pushes += 1  # a distinct arrival time per push, whatever the clock resolution
        self._latest = LatestFrame(frame, datetime.now(UTC), time.monotonic() + self._pushes)

    def latest_frame(self) -> LatestFrame | None:
        return self._latest

    def latest_detected_frame(self):
        return self.detected  # (LatestFrame, FrameDetections) from the live filter, or None


def test_frame_to_bgr_keeps_size_and_content() -> None:
    from av.video.reformatter import VideoReformatter

    image = sharp_image(640, 360)
    frame = VideoFrame.from_ndarray(image, format="bgr24").reformat(format="yuv420p")
    out = frame_to_bgr(frame, VideoReformatter())
    assert out.shape == image.shape and out.dtype == np.uint8
    assert np.abs(out.astype(int) - image.astype(int)).mean() < 12  # yuv420 round trip


def test_sampler_stores_blurred_frames_through_the_pipeline_and_skips_repeats() -> None:
    face = Box(500, 200, 160, 200)
    pipeline, storage, sink, _ = make_pipeline(faces=FakeFaces([face]))
    stream = FakeStream()
    sampler = ServerSampler(stream, pipeline, sample_fps=2)

    async def run():
        assert await sampler.sample_once() is None  # no frame yet
        stream.push(sharp_image(seed=1))
        first = await sampler.sample_once()
        again = await sampler.sample_once()  # same frame object: not sampled twice
        stream.push(sharp_image(seed=1))  # new frame, same scene
        duplicate = await sampler.sample_once()
        stream.push(sharp_image(seed=2))
        second = await sampler.sample_once()
        stream.publisher_session_id = None  # phone stopped
        stopped = await sampler.sample_once()
        return first, again, duplicate, second, stopped

    first, again, duplicate, second, stopped = asyncio.run(run())
    assert first is not None and first.stored
    assert again is None and stopped is None
    assert duplicate is not None and not duplicate.stored and duplicate.reason == "duplicate"
    assert second is not None and second.stored

    assert [f.source for f in sink.frames] == ["server", "server"]
    assert all(e.strategy == "server_only" for e in sink.events)
    assert "decode" not in {e.step for e in sink.events}  # the frame was already in memory
    assert len(storage.objects) == 4
    original = sharp_image(seed=1)
    stored = from_jpeg(storage.objects[sink.frames[0].object_key])
    region = (slice(face.y, face.y + face.h), slice(face.x, face.x + face.w))
    assert stored[region].std() < original[region].std() / 4  # blurred like an upload


def test_sampler_skips_a_sample_when_the_queue_is_full() -> None:
    pipeline, storage, _, _ = make_pipeline(queue=AnalysisQueue(1, max_pending=0))
    stream = FakeStream()
    stream.push(sharp_image())
    sampler = ServerSampler(stream, pipeline, sample_fps=2)
    assert asyncio.run(sampler.sample_once()) is None
    assert storage.objects == {}
