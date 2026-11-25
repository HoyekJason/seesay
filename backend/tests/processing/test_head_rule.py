"""The person head-area backup is skipped for a hand at the frame's edge — and only for that.

Rule (config PERSON_HEAD_SKIP_*): skip when the person box touches the left or right edge AND
the bottom edge AND its top is in the lower 60 % of the frame. Faces are always blurred.

Real-photo checks use consented photos in tests/fixtures/faces/backup/ (git-ignored):
    behind/  seen from behind          → a head-area or face blur, nothing detectable stored
    side/    entering from the side    → a head-area or face blur, nothing detectable stored
    seated/  seated at the frame edge  → a head-area or face blur, nothing detectable stored
    hand/    a hand holding a product  → no blur at all
Each folder's test is skipped (and says so) while the folder is empty.
"""

import asyncio
from pathlib import Path

import pytest

from app.core.config import Settings
from app.processing.faces import Box, HeadRule, YuNetFaceDetector, backup_head_boxes, blur_faces
from app.processing.loader import load_detectors, weights_path
from tests.processing.helpers import (
    FakeFaces,
    FakePersons,
    frame_input,
    from_jpeg,
    make_pipeline,
    sharp_image,
    to_jpeg,
)

W, H = 362, 640  # the portrait frames from the iPhone test of Nov 20
RULE = HeadRule()


def heads(person: Box, faces=(), size=(W, H), rule: HeadRule | None = RULE) -> list[Box]:
    return backup_head_boxes([person], list(faces), 0.3, size=size, rule=rule)


# ------------------------------------------------------------------ the rule


@pytest.mark.parametrize(
    "hand",
    [
        Box(150, 361, 211, 278),  # Nov 20 hand boxes: right edge + bottom, top at 56 %
        Box(2, 301, 353, 338),  # left edge + bottom, top at 47 %
        Box(1, 349, 322, 289),  # left edge + bottom, top at 55 %
    ],
)
def test_a_hand_at_a_side_and_the_bottom_with_a_low_top_gets_no_head_blur(hand: Box) -> None:
    assert heads(hand) == []


@pytest.mark.parametrize(
    ("person", "why"),
    [
        (Box(100, 366, 900, 354), "seated, bottom edge only (the office photos)"),
        (Box(0, 60, 200, 580), "standing at the left edge: top high in the frame"),
        (Box(150, 120, 100, 300), "in the middle of the frame"),
        (Box(0, 300, 120, 200), "left edge but not the bottom"),
        (Box(218, 294, 142, 205), "right edge, not reaching the bottom"),
    ],
)
def test_real_people_keep_the_head_blur(person: Box, why: str) -> None:
    size = (1280, 720) if person.w > W else (W, H)
    assert len(heads(person, size=size)) == 1, why


def test_the_rule_can_be_switched_off_and_needs_the_image_size() -> None:
    hand = Box(2, 301, 353, 338)
    assert len(heads(hand, rule=HeadRule(enabled=False))) == 1
    assert len(heads(hand, rule=None)) == 1
    assert len(backup_head_boxes([hand], [], 0.3)) == 1  # no size: old behaviour


def test_the_thresholds_come_from_config() -> None:
    settings = Settings(
        _env_file=None,
        person_head_skip_hand_at_edge=True,
        person_head_edge_margin=0.05,
        person_head_skip_top_below=0.6,
    )
    assert settings.head_rule == HeadRule(enabled=True, edge_margin=0.05, top_below=0.6)
    # top at 47 %: not below 60 % → this box keeps the head blur with these thresholds
    assert len(heads(Box(2, 301, 353, 338), rule=settings.head_rule)) == 1


def test_a_face_is_blurred_even_inside_a_skipped_hand_box() -> None:
    image = sharp_image(W, H)
    hand = Box(2, 301, 353, 338)
    face = Box(100, 400, 60, 70)
    _, regions = blur_faces(
        image, [face], [hand], padding=0.25, head_fraction=0.3, strength=0.2, head_rule=RULE
    )
    assert regions == 1  # the face; the person box contains it, so no head blur anyway
    _, regions = blur_faces(
        image, [], [hand], padding=0.25, head_fraction=0.3, strength=0.2, head_rule=RULE
    )
    assert regions == 0


def test_the_pipeline_skips_the_hand_and_records_why() -> None:
    hand = Box(2, 301, 353, 338, score=0.82)
    pipeline, _, sink, _ = make_pipeline(faces=FakeFaces([]), persons=FakePersons([hand]))
    result = asyncio.run(pipeline.ingest(frame_input(sharp_image(W, H))))
    assert result.stored and result.frame is not None and result.frame.faces_blurred == 0
    blur = next(e for e in sink.events if e.step == "blur")
    assert blur.detail["items"] == []
    assert blur.detail["skipped"] == [
        {
            "source": "person_head",
            "reason": "hand_at_edge",
            "person_confidence": 0.82,
            "person_box": [2, 301, 353, 338],
        }
    ]


# ------------------------------------------------------------------ real photos

BACKUP_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "faces" / "backup"


def photos(kind: str) -> list[Path]:
    folder = BACKUP_DIR / kind
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})


@pytest.fixture(scope="module")
def real():
    settings = Settings(_env_file=None)
    detectors = load_detectors(settings)
    if not detectors.ready:
        pytest.skip(f"model weights not available: {detectors.errors}")
    strict = YuNetFaceDetector(weights_path(settings, settings.yunet_model), score_threshold=0.3)
    lenient = settings.model_copy(deep=True)  # this test is about the blur, not photo quality
    lenient.thresholds.blur_min_laplacian_var = 0
    lenient.thresholds.blur_reject_below = 0
    lenient.thresholds.brightness_min, lenient.thresholds.brightness_max = 0, 255
    lenient.thresholds.brightness_reject_below = 0
    return lenient, detectors, strict


def store(photo: Path, settings, detectors):
    import cv2

    original = from_jpeg(to_jpeg(cv2.imread(str(photo)), 95))
    pipeline, storage, sink, _ = make_pipeline(detectors=detectors, settings=settings)
    result = asyncio.run(pipeline.ingest(frame_input(original)))
    assert result.stored, f"{photo.name}: {result.reason}"
    blur = next(e for e in sink.events if e.step == "blur")
    return result, storage, sink, blur


@pytest.mark.parametrize("kind", ["behind", "side", "seated"])
def test_people_photos_folders_are_present(kind: str) -> None:
    if not photos(kind):
        pytest.skip(f"no photos in {BACKUP_DIR / kind} — the {kind} check did NOT run")


@pytest.mark.parametrize(
    "photo",
    photos("behind") + photos("side") + photos("seated"),
    ids=lambda p: f"{p.parent.name}/{p.name}",
)
def test_a_person_is_still_blurred_and_nothing_detectable_is_stored(photo: Path, real) -> None:
    settings, detectors, strict = real
    result, storage, sink, blur = store(photo, settings, detectors)
    sources = [item["source"] for item in blur.detail["items"]]
    assert result.frame is not None and result.frame.faces_blurred >= 1, (
        f"{photo.name}: no blur at all (skipped: {blur.detail['skipped']})"
    )
    assert {"face", "person_head"} & set(sources), sources
    frame = sink.frames[0]
    for name, key in (("image", frame.object_key), ("thumbnail", frame.thumb_key)):
        left = strict.detect(from_jpeg(storage.objects[key]))
        assert left == [], f"{photo.name}: face still detectable in the stored {name}: {left}"


def test_hand_photos_folder_is_present() -> None:
    if not photos("hand"):
        pytest.skip(f"no photos in {BACKUP_DIR / 'hand'} — the hand check did NOT run")


@pytest.mark.parametrize("photo", photos("hand"), ids=lambda p: f"hand/{p.name}")
def test_a_hand_holding_a_product_gets_no_blur(photo: Path, real) -> None:
    settings, detectors, _ = real
    result, _, sink, blur = store(photo, settings, detectors)
    recheck = next(e for e in sink.events if e.step == "recheck")
    assert result.frame is not None and result.frame.faces_blurred == 0, (
        f"{photo.name}: blurred {blur.detail['items']} + re-check {recheck.detail['items']}"
    )
