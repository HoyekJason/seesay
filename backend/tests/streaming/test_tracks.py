"""Pure helpers of the viewer track: downscale size, frame pacing, thread-safe scaling."""

import random
import subprocess
import sys
from pathlib import Path

import pytest

from app.streaming.tracks import FramePacer, target_size

BACKEND_DIR = Path(__file__).resolve().parents[2]

# Regression: several viewers scaling the SAME relay frame in worker threads used to crash the
# process (shared swscale context cached on the frame by frame.reformat()). Run in a subprocess
# so a native crash fails this test instead of killing pytest.
CONCURRENT_SCALE_SCRIPT = """
import av
from concurrent.futures import ThreadPoolExecutor
from av.video.reformatter import VideoReformatter
from app.streaming.tracks import scale_frame

frame = av.VideoFrame(1280, 720, "yuv420p")
for p in frame.planes:
    p.update(bytes([90]) * p.buffer_size)

def worker(_):
    reformatter = VideoReformatter()  # one per viewer, as ForwardingTrack does
    for _ in range(300):
        out = scale_frame(frame, 640, reformatter)
        assert (out.width, out.height) == (640, 360) and out is not frame
    return True

with ThreadPoolExecutor(8) as pool:
    assert all(pool.map(worker, range(8)))
print("ok")
"""


def test_concurrent_scaling_of_a_shared_frame_does_not_crash() -> None:
    result = subprocess.run(
        [sys.executable, "-c", CONCURRENT_SCALE_SCRIPT],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, f"exit {result.returncode}: {result.stderr[-500:]}"
    assert result.stdout.strip() == "ok"


@pytest.mark.parametrize(
    ("src", "expected"),
    [
        ((1280, 720), (640, 360)),
        ((720, 1280), (360, 640)),
        ((1920, 1080), (640, 360)),
        ((640, 480), (640, 480)),  # never upscaled
        ((321, 241), (320, 240)),  # even dimensions for yuv420p
    ],
)
def test_target_size(src: tuple[int, int], expected: tuple[int, int]) -> None:
    assert target_size(*src, max_side=640) == expected


def _sent_over(seconds: float, source_fps: float, jitter_s: float, target_fps: float) -> int:
    rng = random.Random(42)
    pacer = FramePacer(target_fps)
    period = 1 / source_fps
    times = [
        i * period + rng.uniform(-jitter_s, jitter_s) for i in range(int(seconds * source_fps))
    ]
    return sum(pacer.should_send(t) for t in sorted(times))


def test_jittery_30fps_source_gives_15fps() -> None:
    sent = _sent_over(10, source_fps=30, jitter_s=0.010, target_fps=15)
    assert 145 <= sent <= 151


def test_slow_source_passes_through_without_bursts() -> None:
    sent = _sent_over(10, source_fps=10, jitter_s=0.005, target_fps=15)
    assert 98 <= sent <= 100


def test_restarts_after_a_gap_instead_of_bursting() -> None:
    pacer = FramePacer(15)
    assert pacer.should_send(0.0)
    # 5 s without frames (publisher restarting), then frames again at 30 fps
    sent = [pacer.should_send(5.0 + i / 30) for i in range(6)]
    assert sent == [True, False, True, False, True, False]
