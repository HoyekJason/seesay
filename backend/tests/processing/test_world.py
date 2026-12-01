"""YOLO-World on keyframes (0.13.0): the worker (queue of one, storage, keyframe warnings) with
a fake detector, and the real model on openly licensed Commons photos
(tests/fixtures/world/, git-ignored, credits in CREDITS.md; skipped without them)."""

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
import pytest

from app.assistant.safety import claims_safety
from app.core.config import REPO_ROOT, Settings
from app.core.events import EventBus
from app.processing.faces import Box, Detection
from app.processing.world import LABELS, PROMPT_LABEL, merge_same_label
from app.streaming.obstacles import ObstacleMonitor, phrases
from app.workers.world import WorldJob, WorldQueue
from tests.processing.helpers import sharp_image, to_jpeg

W, H = 1280, 720
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "world"


class FakeDetector:
    def __init__(self, found: list[Detection] | None = None, fail: bool = False) -> None:
        self.found, self.fail, self.calls = found or [], fail, 0

    def detect(self, image_bgr: np.ndarray) -> list[Detection]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("model broken")
        return list(self.found)


class FakeSink:
    def __init__(self) -> None:
        self.saved: list[tuple] = []

    async def save_world(self, frame_id, detections, events) -> bool:
        self.saved.append((frame_id, list(detections), list(events)))
        return True


def big(label: str, conf: float = 0.6) -> Detection:
    """Covers 25 % of the frame, centred."""
    w, h = W // 2, H // 2
    return Detection(label, conf, Box(W // 4, H // 4, w, h))


def job(age_s: float = 0.5) -> WorldJob:
    return WorldJob(uuid4(), uuid4(), to_jpeg(sharp_image(W, H)), NOW - timedelta(seconds=age_s))


def queue(found: list[Detection], fail: bool = False) -> tuple[WorldQueue, FakeSink, EventBus]:
    sink, bus = FakeSink(), EventBus()
    rule = Settings(_env_file=None).world_obstacle_rule
    max_age = Settings(_env_file=None).world_warning_max_age_s  # the default, 4 s
    q = WorldQueue(
        FakeDetector(found, fail), sink, bus, ObstacleMonitor(rule), max_age, lambda: NOW
    )
    return q, sink, bus


async def _events(bus: EventBus, run) -> tuple[object, list[dict]]:
    async with bus.subscribe() as stream:
        result = await run()
        return result, [stream.get_nowait() for _ in range(stream.qsize())]


# ------------------------------------------------------------------ vocabulary


def test_the_backend_mapping_matches_the_saved_vocabulary() -> None:
    sys.path.insert(0, str(REPO_ROOT / "models"))
    try:
        import make_world_model as maker
    finally:
        sys.path.pop(0)
    assert list(PROMPT_LABEL) == maker.VOCABULARY
    for prompt, label in maker.PROMPTS.items():
        assert PROMPT_LABEL[prompt] == label
    assert all(PROMPT_LABEL[p] is None for p in maker.BACKGROUND)
    assert set(maker.PROMPTS.values()) == set(LABELS)


def test_wordings_of_one_label_are_merged() -> None:
    a = Detection("door", 0.6, Box(0, 0, 100, 200))
    b = Detection("door", 0.3, Box(5, 5, 100, 200))  # "wooden door" on the same door
    c = Detection("stairs", 0.4, Box(5, 5, 100, 200))  # another label: kept
    d = Detection("door", 0.5, Box(600, 0, 100, 200))  # another door: kept
    assert merge_same_label([b, a, c, d]) == [a, d, c]


# ------------------------------------------------------------------ worker


def test_labels_are_stored_and_a_door_warns_with_its_keyframe_age() -> None:
    q, sink, bus = queue([big("door"), big("paper", 0.3)])

    async def run():
        q.on_obstacle = None
        try:
            return await _events(bus, lambda: q.process(job(age_s=0.7)))
        finally:
            await q.stop()

    found, events = asyncio.run(run())
    assert {d.label for d in found} == {"door", "paper"}
    _, saved, steps = sink.saved[0]
    assert {d.label for d in saved} == {"door", "paper"}
    assert steps[0].step == "world" and steps[0].kept and steps[0].duration_ms is not None
    warnings = [e for e in events if e["type"] == "obstacle.warning"]
    assert len(warnings) == 1  # door only: paper is for search
    warning = warnings[0]
    assert warning["label"] == "door" and warning["source"] == "keyframe"
    assert warning["age_s"] == 0.7
    assert warning["phrases"] == {
        "en": "Door ahead.",
        "fr": "Une porte devant vous.",
        "ar": "باب أمامك.",
        "ar-lb": "باب قدامك.",
    }


@pytest.mark.parametrize("label", ["stairs", "pole"])
def test_stairs_and_poles_warn_too(label: str) -> None:
    q, _, bus = queue([big(label)])

    async def run():
        try:
            return await _events(bus, lambda: q.process(job()))
        finally:
            await q.stop()

    _, events = asyncio.run(run())
    assert [e["label"] for e in events if e["type"] == "obstacle.warning"] == [label]


@pytest.mark.parametrize("label", ["paper", "sign"])
def test_paper_and_signs_never_warn(label: str) -> None:
    q, _, bus = queue([big(label)])

    async def run():
        try:
            return await _events(bus, lambda: q.process(job()))
        finally:
            await q.stop()

    _, events = asyncio.run(run())
    assert not [e for e in events if e["type"] == "obstacle.warning"]


def test_the_default_age_limit_is_4_s() -> None:
    assert Settings(_env_file=None).world_warning_max_age_s == 4.0


def test_a_keyframe_3_4_s_old_still_warns() -> None:
    """The age measured on the office CPU (Dec 1): with the old 2 s limit it was dropped."""
    q, _, bus = queue([big("door")])

    async def run():
        try:
            return await _events(bus, lambda: q.process(job(age_s=3.4)))
        finally:
            await q.stop()

    _, events = asyncio.run(run())
    warnings = [e for e in events if e["type"] == "obstacle.warning"]
    assert [w["label"] for w in warnings] == ["door"] and warnings[0]["age_s"] == 3.4


def test_a_keyframe_older_than_4_s_does_not_warn_but_is_stored() -> None:
    q, sink, bus = queue([big("stairs")])

    async def run():
        try:
            return await _events(bus, lambda: q.process(job(age_s=4.5)))
        finally:
            await q.stop()

    _, events = asyncio.run(run())
    assert not [e for e in events if e["type"] == "obstacle.warning"]
    assert [d.label for d in sink.saved[0][1]] == ["stairs"]


def test_the_queue_holds_one_frame_and_the_newest_replaces_a_waiting_one() -> None:
    q, sink, _ = queue([])

    async def run():
        first, second = job(), job()
        q.start()
        q.submit(first)
        q.submit(second)  # replaces `first` before the worker took it
        await asyncio.sleep(0.05)
        assert q.depth == 0  # the worker took `second`
        await asyncio.sleep(0.2)
        await q.stop()
        return first, second

    first, _ = asyncio.run(run())
    assert q.skipped == 1
    steps = {(saved[0], event.step) for saved in sink.saved for event in saved[2]}
    assert (first.frame_id, "world_skipped") in steps


def test_a_failing_detector_is_recorded_and_nothing_is_stored() -> None:
    q, sink, _ = queue([], fail=True)

    async def run():
        try:
            return await q.process(job())
        finally:
            await q.stop()

    assert asyncio.run(run()) == []
    _, saved, steps = sink.saved[0]
    assert saved == [] and steps[0].step == "world" and not steps[0].kept


@pytest.mark.parametrize("label", ["door", "stairs", "pole"])
@pytest.mark.parametrize("reason", ["close", "approaching"])
def test_keyframe_phrases_pass_the_safety_filter(label: str, reason: str) -> None:
    for text in phrases(label, reason).values():
        assert not claims_safety(text), text


def test_off_by_default_nothing_is_loaded() -> None:
    from app.processing.loader import load_world_detector

    settings = Settings(_env_file=None)
    assert settings.world_detection_enabled is False
    assert load_world_detector(settings) == (None, "disabled (WORLD_DETECTION_ENABLED=false)")


# ------------------------------------------------------------------ the real model


@pytest.fixture(scope="module")
def world():
    from app.processing.loader import load_world_detector

    detector, error = load_world_detector(Settings(_env_file=None, world_detection_enabled=True))
    if detector is None:
        pytest.skip(f"YOLO-World not available: {error}")
    if not FIXTURES.is_dir() or not any(FIXTURES.glob("*.jpg")):
        pytest.skip(f"no Commons photos in {FIXTURES}")
    yield detector
    close = getattr(detector, "close", None)
    if close is not None:  # the one-thread process
        close()


def _labels(world, name: str) -> dict[str, float]:
    image = cv2.imread(str(FIXTURES / name))
    assert image is not None, name
    best: dict[str, float] = {}
    for found in world.detect(image):
        best[found.label] = max(best.get(found.label, 0.0), found.confidence)
    return best


@pytest.mark.parametrize("name", ["door_near.jpg", "door_far.jpg"])
def test_real_doors_are_found(world, name: str) -> None:
    assert _labels(world, name).get("door", 0) >= 0.2


@pytest.mark.parametrize("name", ["stairs_down_1.jpg", "stairs_up_1.jpg", "stairs_up_2.jpg"])
def test_real_stairs_are_found(world, name: str) -> None:
    assert _labels(world, name).get("stairs", 0) >= 0.2


def test_the_plain_wall_stays_below_the_threshold(world) -> None:
    assert _labels(world, "wall.jpg") == {}


@pytest.mark.parametrize("name", ["paper_1.jpg", "paper_2.jpg"])
def test_known_limit_paper_is_not_found_on_these_photos(world, name: str) -> None:
    """Documented limit (Nov 30): paper scores below 0.2 here. If this starts failing, the
    model got better: update docs/technical/world.md."""
    assert "paper" not in _labels(world, name)


# ------------------------------------------------------------------ pause and process


def test_the_worker_waits_while_a_question_is_answered() -> None:
    q, sink, _ = queue([])

    async def run():
        q.start()
        q.pause()
        q.submit(job())
        await asyncio.sleep(0.2)
        before = len(sink.saved)  # nothing analysed while paused
        q.resume()
        await asyncio.sleep(0.3)
        after = len(sink.saved)
        await q.stop()
        return before, after

    before, after = asyncio.run(run())
    assert before == 0 and after == 1


def test_the_separate_process_uses_one_thread_and_finds_a_door() -> None:
    """The real child process (spawned): one torch thread, same results as in-process."""
    from app.processing.loader import weights_path
    from app.processing.world_process import WorldProcess

    settings = Settings(_env_file=None)
    model = weights_path(settings, settings.world_model)
    photo = FIXTURES / "door_near.jpg"
    if not model.is_file() or not photo.is_file():
        pytest.skip("YOLO-World model or Commons photos missing")
    process = WorldProcess(model, settings.world_min_confidence, settings.world_imgsz)
    try:
        assert process.child_threads == 1
        found, size = process.detect_jpeg(photo.read_bytes())
        assert size[0] > 0 and any(d.label == "door" and d.confidence >= 0.2 for d in found)
    finally:
        process.close()
    assert not process.alive


@pytest.mark.parametrize("label", ["door", "stairs", "pole"])
def test_keyframe_labels_have_phrases_in_every_wording(label: str) -> None:
    """iPhone test (Dec 1): door / stairs were never spoken — they do have their phrases."""
    for reason in ("close", "approaching"):
        texts = phrases(label, reason)
        assert set(texts) == {"en", "fr", "ar", "ar-lb"}
        assert all(text and label not in ("", None) for text in texts.values())
    assert phrases("door", "close")["en"] == "Door ahead."
    assert phrases("stairs", "close")["fr"] == "Un escalier devant vous."
    assert phrases("pole", "close")["ar-lb"] == "عمود قدامك."
