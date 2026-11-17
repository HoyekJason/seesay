"""Stage 1 additions: the recoverable bands, enhancement and the stored object list."""

import asyncio

import cv2
import numpy as np
import pytest

from app.core.config import Thresholds
from app.processing.enhance import apply_clahe, apply_unsharp, enhance
from app.processing.faces import Box, Detection, FrameDetections
from app.processing.quality import assess
from tests.processing.helpers import (
    FakeFaces,
    FakePersons,
    frame_input,
    from_jpeg,
    make_pipeline,
    make_settings,
    sharp_image,
)

T = Thresholds()
SHARP = sharp_image()
DARK = (SHARP * 0.25).astype(np.uint8)  # brightness ~32: recoverable
VERY_DARK = (SHARP * 0.12).astype(np.uint8)  # brightness ~15: rejected
SOFT = cv2.GaussianBlur(SHARP, (0, 0), 2.0)  # blur score ~64: recoverable
BLURRY = cv2.GaussianBlur(SHARP, (0, 0), 3.0)  # blur score ~23: rejected
FACE = Box(500, 200, 160, 200)


class FakeObjects(FakePersons):
    """Object detector double: one inference returns every class."""

    def __init__(self, detections: list[Detection], log: list[str] | None = None) -> None:
        super().__init__([], log)
        self.detections = detections

    def detect(self, image_bgr, labels=None):
        self.log.append("objects")
        assert labels is None, "the pipeline must ask for every class in one inference"
        return list(self.detections)


# ------------------------------------------------------------------ bands


def test_quality_bands() -> None:
    good = assess(SHARP, T)
    assert good.reason is None and not good.needs_clahe and not good.needs_sharpen

    dark = assess(DARK, T)
    assert 20 <= dark.brightness < 40
    assert dark.reason is None and dark.needs_clahe  # recoverable, not rejected

    soft = assess(SOFT, T)
    assert 60 <= soft.blur_score <= 100
    assert soft.reason is None and soft.needs_sharpen and not soft.needs_clahe

    assert assess(VERY_DARK, T).reason == "too_dark"  # below 20: still rejected
    assert assess(BLURRY, T).reason == "blurry"  # below 60: still rejected


def test_band_limits_come_from_the_thresholds() -> None:
    strict = Thresholds(brightness_reject_below=40, blur_reject_below=100)
    assert assess(DARK, strict).reason == "too_dark"
    assert assess(SOFT, strict).reason == "blurry"


# ------------------------------------------------------------------ enhancement


def test_clahe_brightens_a_dark_frame_without_touching_the_input() -> None:
    before = DARK.copy()
    out = apply_clahe(DARK)
    assert out.shape == DARK.shape and out.dtype == np.uint8
    assert np.array_equal(DARK, before)
    assert assess(out, T).brightness > assess(DARK, T).brightness + 15


def test_unsharp_mask_raises_the_blur_score() -> None:
    out = apply_unsharp(SOFT)
    assert out.shape == SOFT.shape
    assert assess(out, T).blur_score > assess(SOFT, T).blur_score * 1.2


def test_enhancement_does_not_move_pixels() -> None:
    """A box found in the original picture must still cover the same thing afterwards."""
    image = np.full((240, 320, 3), 30, np.uint8)
    image[100:140, 150:210] = 60  # one rectangle, slightly brighter than the background
    out = enhance(image, clahe=True, sharpen=True)

    def bounds(picture: np.ndarray) -> tuple[int, int, int, int]:
        gray = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY).astype(int)
        threshold = (int(gray.min()) + int(gray.max())) // 2
        ys, xs = np.nonzero(gray > threshold)
        return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())

    assert bounds(out) == bounds(image) == (150, 100, 209, 139)
    assert enhance(image, clahe=False, sharpen=False) is not image  # always a new array


# ------------------------------------------------------------------ pipeline: enhancement


def run(pipeline, image):
    return asyncio.run(pipeline.ingest(frame_input(jpeg=None, image=image)))


def test_dark_frame_is_enhanced_stored_and_recorded() -> None:
    pipeline, storage, sink, _ = make_pipeline(faces=FakeFaces([FACE]))
    result = run(pipeline, DARK)

    assert result.stored and result.frame is not None and result.frame.enhanced
    frame = sink.frames[0]
    assert frame.enhanced is True
    assert frame.brightness == pytest.approx(assess(DARK, T).brightness)  # score BEFORE
    step = next(e for e in sink.events if e.step == "enhance")
    assert step.kept and step.detail["clahe"] is True
    assert step.detail["brightness_after"] > step.detail["brightness_before"] + 15
    assert step.detail["blur_after"] > step.detail["blur_before"]
    # the stored image is the enhanced one (brighter than the input) and still blurred
    stored = from_jpeg(storage.objects[frame.object_key])
    assert assess(stored, T).brightness > assess(DARK, T).brightness + 15
    region = (slice(FACE.y, FACE.y + FACE.h), slice(FACE.x, FACE.x + FACE.w))
    assert stored[region].std() < apply_clahe(DARK)[region].std() / 3
    order = [e.step for e in sink.events]
    assert order.index("persons") < order.index("enhance") < order.index("blur")


def test_soft_frame_is_sharpened_and_a_good_frame_is_left_alone() -> None:
    pipeline, _, sink, _ = make_pipeline()
    assert run(pipeline, SOFT).stored
    step = next(e for e in sink.events if e.step == "enhance")
    assert step.detail["sharpen"] is True and step.detail["clahe"] is False
    assert sink.frames[0].enhanced is True

    pipeline, _, sink, _ = make_pipeline()
    assert run(pipeline, SHARP).stored
    assert sink.frames[0].enhanced is False
    assert "enhance" not in [e.step for e in sink.events]


@pytest.mark.parametrize(("image", "reason"), [(VERY_DARK, "too_dark"), (BLURRY, "blurry")])
def test_frames_below_the_bands_are_still_rejected(image, reason: str) -> None:
    pipeline, storage, sink, _ = make_pipeline()
    result = run(pipeline, image)
    assert not result.stored and result.reason == reason
    assert storage.objects == {} and sink.frames == []


def test_a_dark_frame_that_is_blurry_after_brightening_is_rejected() -> None:
    dark_and_soft = (cv2.GaussianBlur(SHARP, (0, 0), 4.0) * 0.25).astype(np.uint8)
    assert assess(dark_and_soft, T).needs_clahe
    pipeline, storage, sink, _ = make_pipeline()
    result = run(pipeline, dark_and_soft)
    assert not result.stored and result.reason == "blurry"
    assert storage.objects == {} and sink.frames == []
    step = next(e for e in sink.events if e.step == "enhance")
    assert step.kept is False


# ------------------------------------------------------------------ pipeline: objects

CHAIR = Detection("chair", 0.81, Box(100, 300, 200, 300))
WEAK_CUP = Detection("cup", 0.31, Box(700, 400, 60, 80))
PERSON = Detection("person", 0.28, Box(900, 100, 200, 500))


def test_objects_come_from_one_inference_and_are_stored_by_threshold() -> None:
    log: list[str] = []
    detector = FakeObjects([CHAIR, WEAK_CUP, PERSON], log)
    pipeline, _, sink, bus = make_pipeline(faces=FakeFaces([], log), persons=detector)

    async def go():
        async with bus.subscribe() as queue:
            return await pipeline.ingest(frame_input(jpeg=None, image=SHARP)), queue.get_nowait()

    result, event = asyncio.run(go())
    assert result.stored and log.count("objects") == 1  # no second inference
    frame = sink.frames[0]
    # chair 0.81 kept; cup 0.31 is below 0.4; the person is kept at the detector's threshold
    assert sink.objects[frame.id] == [CHAIR, PERSON]
    assert frame.informative is True
    assert result.frame.faces_blurred == 1  # the person's head area (no face detected)
    assert event["type"] == "frame.stored" and event["objects"] == ["chair", "person"]


def test_object_threshold_is_configurable_and_no_object_means_not_informative_yet() -> None:
    detector = FakeObjects([CHAIR, WEAK_CUP])
    settings = make_settings(object_store_confidence=0.3)
    pipeline, _, sink, _ = make_pipeline(persons=detector, settings=settings)
    assert run(pipeline, SHARP).stored
    assert sink.objects[sink.frames[0].id] == [CHAIR, WEAK_CUP]

    pipeline, _, sink, _ = make_pipeline()
    assert run(pipeline, SHARP).stored
    assert sink.objects[sink.frames[0].id] == [] and sink.frames[0].informative is False


def test_reused_live_result_supplies_the_objects_without_any_inference() -> None:
    log: list[str] = []
    pipeline, _, sink, _ = make_pipeline(faces=FakeFaces([], log), persons=FakeObjects([], log))
    live = FrameDetections(
        faces=(FACE,),
        persons=(PERSON.box,),
        width=1280,
        height=720,
        objects=(CHAIR, WEAK_CUP, PERSON),
    )
    result = asyncio.run(pipeline.ingest(frame_input(jpeg=None, image=SHARP, detections=live)))
    assert result.stored and log == []
    assert sink.objects[sink.frames[0].id] == [CHAIR, PERSON]


def test_a_rejected_frame_stores_no_objects() -> None:
    pipeline, _, sink, _ = make_pipeline(persons=FakeObjects([CHAIR]))
    assert not run(pipeline, BLURRY).stored
    assert sink.objects == {}
