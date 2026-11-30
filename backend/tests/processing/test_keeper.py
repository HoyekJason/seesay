"""Keeper exception (0.10.0, CLAUDE.md rule 3): only the enrolled keeper's face may stay
unblurred, only on a very confident match, and nobody else's face embedding is ever kept.

1. the rule with a fake recogniser (always run);
2. the pipeline, the re-check, the live filter and the copies for a vision model;
3. guarantees in the code: only processing/keeper.py computes face embeddings, and the
   pipeline hands nothing derived from a face to storage;
4. real photos (git-ignored fixtures, skipped without them): Jason enrolled from 3 photos stays
   unblurred, his face looking down (10_02_51) stays blurred, the faces on the office wall and
   8 synthetic (AI-generated, not real people) faces at 80-400 px stay blurred, alone and next
   to Jason; with the exception off everything is blurred. 10_02_29 and 10_02_59 are left out.
"""

import asyncio
import re
from pathlib import Path

import cv2
import numpy as np
import pytest
from av import VideoFrame

from app.assistant.llm.base import BlurredJpeg
from app.core.config import Settings
from app.processing.faces import Box, YuNetFaceDetector, blur_faces, describe_regions
from app.processing.keeper import (
    EMBEDDING_DIM,
    EnrolmentError,
    Keeper,
    KeeperGate,
    KeeperRule,
    ModelCopyError,
    enrolment_embeddings,
)
from app.processing.loader import Detectors, load_detectors, weights_path
from app.streaming.live_blur import LivePrivacyFilter
from tests.processing.helpers import (
    FakeFaces,
    FakePersons,
    FakeRecheck,
    frame_input,
    from_jpeg,
    make_pipeline,
    make_settings,
    sharp_image,
    to_jpeg,
)
from tests.processing.test_faces import EXCLUDED_PHOTOS, FACES_DIR, _read

RULE = KeeperRule()  # cosine >= 0.50 on 2 of 3, face >= 60 px, YuNet score >= 0.8
LANDMARKS = tuple(float(v) for v in range(10))


def face(x: int, y: int = 200, w: int = 160, h: int = 200, score: float = 0.93) -> Box:
    return Box(x, y, w, h, score=score, landmarks=LANDMARKS)


def unit(*values: float) -> np.ndarray:
    vector = np.zeros(EMBEDDING_DIM, np.float32)
    vector[: len(values)] = values
    return vector / np.linalg.norm(vector)


ENROLLED = np.stack([unit(1, 0.1), unit(1, -0.1), unit(1, 0, 0.1)])
KEEPER = face(200)
STRANGER = face(800)


class FakeRecognizer:
    """Embedding by the face's x position: KEEPER -> close to the enrolment, others far."""

    name = "fake"

    def __init__(self, vectors: dict[int, np.ndarray] | None = None, fail: bool = False) -> None:
        self.vectors = vectors or {KEEPER.x: unit(1, 0.05), STRANGER.x: unit(0, 1)}
        self.fail = fail
        self.calls = 0

    def embed(self, image_bgr: np.ndarray, box: Box) -> np.ndarray:
        self.calls += 1
        if self.fail:
            raise RuntimeError("recogniser broken")
        return self.vectors.get(box.x, unit(0, 0, 1))


def gate(enabled: bool = True, recognizer=None) -> KeeperGate:
    g = KeeperGate(recognizer if recognizer is not None else FakeRecognizer(), RULE)
    g.set_keeper(Keeper("Jason", ENROLLED, enabled))
    return g


def _detail(image: np.ndarray, box: Box) -> float:
    return float(image[box.y : box.y + box.h, box.x : box.x + box.w].std())


# ------------------------------------------------------------------ 1. the rule


def test_only_a_confident_keeper_match_is_kept() -> None:
    split = gate().split(sharp_image(), [KEEPER, STRANGER])
    assert split.keeper_faces == [KEEPER]
    assert split.others == (STRANGER,)
    assert split.keeper[0].matches == 3 and split.keeper[0].best > 0.9


@pytest.mark.parametrize(
    "candidate",
    [
        face(200, w=59),  # smaller than 60 px
        face(200, score=0.79),  # YuNet unsure
        Box(200, 200, 160, 200, score=0.93),  # no landmarks
    ],
    ids=["too_small", "low_score", "no_landmarks"],
)
def test_small_unsure_or_unaligned_faces_are_never_compared(candidate: Box) -> None:
    recognizer = FakeRecognizer({200: unit(1, 0.05)})
    split = gate(recognizer=recognizer).split(sharp_image(), [candidate])
    assert split.keeper == () and split.others == (candidate,)
    assert recognizer.calls == 0


def test_one_matching_enrolment_photo_is_not_enough() -> None:
    # Three different enrolled vectors; the face matches the first one only.
    g = KeeperGate(FakeRecognizer({200: unit(1, 0, 0, 0.2)}), RULE)
    g.set_keeper(Keeper("Jason", np.stack([unit(1), unit(0, 1), unit(0, 0, 1)]), True))
    assert g.split(sharp_image(), [face(200)]).keeper == ()


def test_between_the_opencv_threshold_and_ours_is_blurred() -> None:
    # 0.363 <= cosine < 0.50 for every enrolled face: OpenCV would call it a match, we do not.
    target = ENROLLED.mean(axis=0) * 0.42 + unit(0, 0, 0, 0, 1) * 0.9
    target /= np.linalg.norm(target)
    cos = ENROLLED @ target
    assert ((cos >= 0.363) & (cos < 0.5)).all(), cos
    assert (
        gate(recognizer=FakeRecognizer({200: target})).split(sharp_image(), [face(200)]).keeper
        == ()
    )


@pytest.mark.parametrize("state", ["off", "no_keeper", "no_recognizer", "recognizer_fails"])
def test_everyone_is_blurred_unless_the_exception_can_work(state: str) -> None:
    if state == "off":
        g = gate(enabled=False)
    elif state == "no_keeper":
        g = KeeperGate(FakeRecognizer(), RULE)
    elif state == "no_recognizer":
        g = KeeperGate(None, RULE)
        g.set_keeper(Keeper("Jason", ENROLLED, True))
    else:
        g = gate(recognizer=FakeRecognizer(fail=True))
    split = g.split(sharp_image(), [KEEPER, STRANGER])
    assert split.keeper == () and split.others == (KEEPER, STRANGER)
    assert g.active_name is None or state == "recognizer_fails"


def test_switching_off_and_deleting_take_effect_on_the_next_picture() -> None:
    g = gate()
    assert g.split(sharp_image(), [KEEPER]).keeper
    g.set_enabled(False)
    assert not g.split(sharp_image(), [KEEPER]).keeper and g.active_name is None
    g.set_enabled(True)
    assert g.active_name == "Jason"
    g.set_keeper(None)
    assert not g.split(sharp_image(), [KEEPER]).keeper


def test_the_keeper_face_and_its_person_box_are_not_blurred_but_a_stranger_is() -> None:
    original = sharp_image()
    keeper_person = Box(150, 150, 260, 500)  # contains the keeper's face
    blurred, regions = blur_faces(
        original,
        [STRANGER],
        [keeper_person],
        padding=0.25,
        head_fraction=0.3,
        strength=0.2,
        keep=[KEEPER],
    )
    assert regions == 1  # only the stranger; no head-area backup over the keeper
    assert _detail(blurred, KEEPER) == pytest.approx(_detail(original, KEEPER))
    assert _detail(blurred, STRANGER) < 0.5 * _detail(original, STRANGER)
    items, skipped = describe_regions(
        [STRANGER], [keeper_person], padding=0.25, head_fraction=0.3, keep=[KEEPER]
    )
    assert [i["source"] for i in items] == ["face"]
    assert skipped[0]["reason"] == "keeper"


def test_enrolment_needs_one_clear_face_per_photo_and_one_person() -> None:
    images = [sharp_image(seed=i) for i in range(3)]
    keeper_vectors = iter([unit(1, 0.1), unit(1, -0.1), unit(1, 0, 0.1)])

    class Seq:
        name = "fake"

        def __init__(self, vectors):
            self.vectors = iter(vectors)

        def embed(self, image, box):
            return next(self.vectors)

    ok = enrolment_embeddings(Seq(keeper_vectors), lambda img: [KEEPER], images, RULE)
    assert ok.shape == (3, EMBEDDING_DIM)

    with pytest.raises(EnrolmentError) as two_faces:
        enrolment_embeddings(Seq([]), lambda img: [KEEPER, STRANGER], images, RULE)
    assert two_faces.value.code == "no_single_face" and two_faces.value.photo == 1

    # small faces around the main one do not count (posters on a wall)
    tiny = face(20, w=20)
    assert enrolment_embeddings(
        Seq([unit(1, 0.1), unit(1, -0.1), unit(1, 0, 0.1)]),
        lambda img: [KEEPER, tiny],
        images,
        RULE,
    ).shape == (3, EMBEDDING_DIM)

    with pytest.raises(EnrolmentError) as mixed:
        enrolment_embeddings(
            Seq([unit(1, 0.1), unit(1, -0.1), unit(0, 1)]), lambda img: [KEEPER], images, RULE
        )
    assert mixed.value.code == "not_same_person" and mixed.value.photo == 3


# ------------------------------------------------------------------ 2. pipeline, live, model


def _ingest(g: KeeperGate | None, recheck: FakeRecheck | None = None):
    pipeline, storage, sink, _ = make_pipeline(
        faces=FakeFaces([KEEPER, STRANGER]),
        persons=FakePersons([]),
        recheck=recheck or FakeRecheck(),
        keeper=g,
    )
    original = sharp_image()
    result = asyncio.run(pipeline.ingest(frame_input(original)))
    assert result.stored, result.reason
    stored = from_jpeg(storage.objects[sink.frames[0].object_key])
    return original, stored, sink.frames[0], sink


def test_pipeline_keeps_the_keeper_and_blurs_the_stranger() -> None:
    original, stored, frame, sink = _ingest(gate())
    assert _detail(stored, KEEPER) > 0.8 * _detail(original, KEEPER)
    assert _detail(stored, STRANGER) < 0.5 * _detail(original, STRANGER)
    assert frame.keeper_visible is True
    assert frame.keeper_boxes == [
        [
            x
            for x in (
                KEEPER.padded(0.25).x,
                KEEPER.padded(0.25).y,
                KEEPER.padded(0.25).w,
                KEEPER.padded(0.25).h,
            )
        ]
    ]
    blur = next(e for e in sink.events if e.step == "blur")
    assert blur.detail["skipped"][0]["reason"] == "keeper"


def test_with_the_exception_off_the_pipeline_blurs_everyone() -> None:
    original, stored, frame, _ = _ingest(gate(enabled=False))
    for box in (KEEPER, STRANGER):
        assert _detail(stored, box) < 0.5 * _detail(original, box)
    assert frame.keeper_visible is False and frame.keeper_boxes is None


def test_the_recheck_applies_the_same_rule() -> None:
    # Round 1 of the re-check "finds" both faces again: the keeper is recognised again and
    # left; the stranger (here: a face the first pass missed) is blurred.
    recheck = FakeRecheck([[KEEPER, STRANGER], [KEEPER]])
    original, stored, frame, sink = _ingest(gate(), recheck)
    assert _detail(stored, KEEPER) > 0.8 * _detail(original, KEEPER)
    event = next(e for e in sink.events if e.step == "recheck")
    assert event.kept and [i["face_box"][0] for i in event.detail["items"]] == [STRANGER.x]
    assert frame.keeper_visible


def test_a_keeper_face_the_recheck_cannot_recognise_is_blurred() -> None:
    # In the final JPEG the same face no longer matches (recogniser now says "stranger"):
    # it is blurred like any face, and the frame no longer counts as showing the keeper.
    calls = {"n": 0}

    class Flaky(FakeRecognizer):
        def embed(self, image_bgr, box):
            calls["n"] += 1
            return unit(1, 0.05) if calls["n"] == 1 else unit(0, 1)

    recheck = FakeRecheck([[KEEPER], []])
    original, stored, frame, _ = _ingest(gate(recognizer=Flaky()), recheck)
    assert _detail(stored, KEEPER) < 0.5 * _detail(original, KEEPER)
    assert frame.keeper_visible is False


def test_a_stored_frame_goes_to_a_vision_model_with_the_keeper_blurred() -> None:
    original, stored, frame, _ = _ingest(gate())
    g = KeeperGate(FakeRecognizer(), RULE, FakeRecheck())
    for_model = from_jpeg(
        BlurredJpeg.from_stored(to_jpeg(stored), frame.keeper_boxes, g.model_copy)
    )
    assert _detail(for_model, KEEPER) < 0.5 * _detail(original, KEEPER)
    assert _detail(for_model, STRANGER) < 0.5 * _detail(original, STRANGER)


def test_live_viewers_see_the_keeper_but_the_model_copy_has_every_face_blurred() -> None:
    detectors = Detectors(
        faces=FakeFaces([]), persons=FakePersons([]), recheck=FakeFaces([KEEPER, STRANGER])
    )
    live = LivePrivacyFilter(make_settings(), detectors, gate())
    original = sharp_image()
    try:
        view, model, regions, found = live.blur_with_model(
            VideoFrame.from_ndarray(original, format="bgr24")
        )
    finally:
        live.shutdown()
    view_image, model_image = view.to_ndarray(), model.to_ndarray()
    assert regions == 1 and found.keeper == (KEEPER,)
    assert _detail(view_image, KEEPER) > 0.8 * _detail(original, KEEPER)
    assert _detail(model_image, KEEPER) < 0.5 * _detail(original, KEEPER)
    for image in (view_image, model_image):
        assert _detail(image, STRANGER) < 0.5 * _detail(original, STRANGER)


def test_a_stored_keeper_frame_is_never_sent_without_its_blur() -> None:
    with pytest.raises(ValueError):
        BlurredJpeg.from_stored(b"jpeg", [[1, 2, 3, 4]], None)
    no_recheck = KeeperGate(FakeRecognizer(), RULE)
    with pytest.raises(ModelCopyError):
        no_recheck.model_copy(to_jpeg(sharp_image()), [[1, 2, 3, 4]])
    # a face that stays detectable after the allowed rounds: not sent
    stubborn = KeeperGate(FakeRecognizer(), RULE, FakeRecheck([[STRANGER]] * 5))
    with pytest.raises(ModelCopyError):
        stubborn.model_copy(to_jpeg(sharp_image()), [[1, 2, 3, 4]])


def test_live_without_a_keeper_face_the_model_gets_the_viewer_copy() -> None:
    detectors = Detectors(
        faces=FakeFaces([]), persons=FakePersons([]), recheck=FakeFaces([STRANGER])
    )
    live = LivePrivacyFilter(make_settings(), detectors, gate())
    try:
        view, model, _, found = live.blur_with_model(
            VideoFrame.from_ndarray(sharp_image(), format="bgr24")
        )
    finally:
        live.shutdown()
    assert model is view and found.keeper == ()


# ------------------------------------------------------------------ 3. guarantees in the code


def test_only_the_keeper_module_computes_face_embeddings() -> None:
    app_dir = Path(__file__).resolve().parents[2] / "app"
    pattern = re.compile(r"FaceRecognizerSF|\.feature\(|\.embed\(|alignCrop")
    users = {
        path.relative_to(app_dir).as_posix()
        for path in app_dir.rglob("*.py")
        if pattern.search(path.read_text(encoding="utf-8"))
    }
    assert users == {"processing/keeper.py"}, users


def test_nothing_derived_from_a_face_reaches_storage() -> None:
    """Strangers and the keeper: the pipeline's outputs (frame row, objects, events) hold no
    vector; the only face numbers are boxes, detector scores and the keeper's match count."""
    _, _, frame, sink = _ingest(gate())

    def floats(value) -> int:  # longest run of floats anywhere in the value
        if isinstance(value, dict):
            return max((floats(v) for v in value.values()), default=0)
        if isinstance(value, list | tuple):
            own = len(value) if value and all(isinstance(v, float) for v in value) else 0
            return max([own, *(floats(v) for v in value)])
        return 0

    from dataclasses import asdict

    assert floats(asdict(frame)) < 10
    for event in sink.events:
        assert floats(event.detail or {}) < 10, event


# ------------------------------------------------------------------ 4. real photos

ENROL = [
    "WIN_20261111_10_02_32_Pro.jpg",
    "WIN_20261111_10_02_39_Pro.jpg",
    "WIN_20261111_10_02_48_Pro.jpg",
]
LOOKING_DOWN = "WIN_20261111_10_02_51_Pro.jpg"
KEEPER_PHOTOS = sorted(
    p for p in FACES_DIR.glob("*.jpg") if p.name not in EXCLUDED_PHOTOS and p.name != LOOKING_DOWN
)
KNOWN_RECHECK_DROPS = frozenset({"WIN_20261111_10_02_47_Pro.jpg"})
STRANGERS = sorted((FACES_DIR.parent / "strangers").glob("*.jpg"))


@pytest.fixture(scope="module")
def real():
    settings = Settings(_env_file=None)
    detectors = load_detectors(settings)
    if not detectors.ready or detectors.recognizer is None:
        pytest.skip(f"model weights not available: {detectors.errors}")
    if not all((FACES_DIR / name).is_file() for name in [*ENROL, LOOKING_DOWN]):
        pytest.skip(f"keeper photos not in {FACES_DIR}")
    strict = YuNetFaceDetector(weights_path(settings, settings.yunet_model), score_threshold=0.3)
    images = [_read(FACES_DIR / name) for name in ENROL]
    embeddings = enrolment_embeddings(
        detectors.recognizer, detectors.faces.detect, images, settings.keeper_rule
    )
    lenient = settings.model_copy(deep=True)
    lenient.thresholds.blur_min_laplacian_var = 0
    lenient.thresholds.blur_reject_below = 0
    lenient.thresholds.brightness_min, lenient.thresholds.brightness_max = 0, 255
    return lenient, detectors, strict, embeddings


def _store(real, image: np.ndarray, enabled: bool = True):
    settings, detectors, _strict, embeddings = real
    g = KeeperGate(detectors.recognizer, settings.keeper_rule, detectors.recheck)
    g.set_keeper(Keeper("Jason", embeddings, enabled))
    pipeline, storage, sink, _ = make_pipeline(detectors=detectors, settings=settings, keeper=g)
    result = asyncio.run(pipeline.ingest(frame_input(jpeg=to_jpeg(image, 95))))
    if not result.stored:
        assert result.reason == "face_recheck_failed", result.reason  # never stored unsafe
        return None
    frame = sink.frames[0]
    stored = from_jpeg(storage.objects[frame.object_key])
    thumb = from_jpeg(storage.objects[frame.thumb_key])
    return stored, thumb, frame, g


def _main_face(real, image: np.ndarray) -> Box:
    return max(real[2].detect(image), key=lambda b: b.area)


@pytest.mark.parametrize("photo", KEEPER_PHOTOS, ids=lambda p: p.name)
def test_real_keeper_stays_unblurred_and_every_other_face_is_blurred(photo: Path, real) -> None:
    image = _read(photo)
    main = _main_face(real, image)
    outcome = _store(real, image)
    if photo.name in KNOWN_RECHECK_DROPS:
        # Measured Nov 30: with the keeper's face unblurred, the 0.3 re-check keeps finding
        # faces in the printed group photos on the wall and drops the frame after 2 rounds
        # (rule 3 unchanged, decided Nov 25). Safe: nothing is stored.
        assert outcome is None, f"{photo.name} is now stored: update KNOWN_RECHECK_DROPS"
        return
    assert outcome is not None, f"{photo.name}: dropped by the re-check"
    stored, _thumb, frame, g = outcome
    left = real[2].detect(stored)
    # Exactly the keeper is still detectable, and it is recognised as the keeper.
    assert left, f"{photo.name}: the keeper's face was blurred"
    assert all(box.iou(main) > 0.3 for box in left), (
        f"{photo.name}: another face is detectable: {left}"
    )
    assert g.split(stored, left).others == (), f"{photo.name}: a detectable face is not the keeper"
    assert frame.keeper_visible and frame.keeper_boxes
    # ... and the copy for a vision model has no detectable face at all.
    jpeg = to_jpeg(stored, 95)
    for_model = from_jpeg(BlurredJpeg.from_stored(jpeg, frame.keeper_boxes, g.model_copy))
    assert real[2].detect(for_model) == [], f"{photo.name}: a face is left in the model's copy"


def test_real_keeper_looking_down_stays_blurred(real) -> None:
    outcome = _store(real, _read(FACES_DIR / LOOKING_DOWN))
    assert outcome is not None
    stored, thumb, frame, _ = outcome
    assert real[2].detect(stored) == [] and real[2].detect(thumb) == []
    assert frame.keeper_visible is False


@pytest.mark.parametrize("photo", KEEPER_PHOTOS, ids=lambda p: p.name)
def test_real_with_the_exception_off_every_face_is_blurred(photo: Path, real) -> None:
    outcome = _store(real, _read(photo), enabled=False)
    assert outcome is not None, f"{photo.name}: dropped with everyone blurred"
    stored, thumb, frame, _ = outcome
    assert real[2].detect(stored) == [] and real[2].detect(thumb) == []
    assert frame.keeper_visible is False


def _synthetic_face(real, path: Path, width: int) -> np.ndarray:
    """The synthetic face scaled so the face is `width` px wide, cropped with a margin."""
    source = cv2.imread(str(path))
    found = max(real[1].faces.detect(source), key=lambda b: b.area)
    k = width / found.w
    scaled = cv2.resize(
        source, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR
    )
    fx, fy, fw, fh = (round(v * k) for v in (found.x, found.y, found.w, found.h))
    m = round(fw * 0.4)
    return scaled[max(0, fy - m) : fy + fh + m, max(0, fx - m) : fx + fw + m].copy()


@pytest.mark.parametrize("width", [80, 150, 250, 400])
@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside_keeper"])
def test_real_synthetic_strangers_stay_blurred(width: int, beside: bool, real) -> None:
    if not STRANGERS:
        pytest.skip("no synthetic faces in tests/fixtures/strangers")
    checked = 0
    for path in STRANGERS:
        crop = _synthetic_face(real, path, width)
        ch, cw = crop.shape[:2]
        if beside:
            canvas = _read(FACES_DIR / ENROL[0])  # keeper on the right half of this photo
            px, py = 20, max(0, (720 - ch) // 2)
            if px + cw > 600 or ch > 720:
                continue  # would cover the keeper
        else:
            canvas = np.full((720, 1280, 3), 128, np.uint8)
            px, py = (1280 - cw) // 2, max(0, (720 - ch) // 2)
            if ch > 720:
                continue
        canvas[py : py + ch, px : px + cw] = crop
        region = Box(px, py, cw, ch)
        assert any(region.contains(b.center) for b in real[2].detect(canvas)), (
            f"{path.name}: not detected: void"
        )
        outcome = _store(real, canvas)
        if outcome is None:
            continue  # dropped by the re-check: nothing stored, nothing to leak
        stored, thumb, frame, _ = outcome
        for name, image in (("image", stored), ("thumbnail", thumb)):
            scale = image.shape[1] / 1280
            area = Box(round(px * scale), round(py * scale), round(cw * scale), round(ch * scale))
            left = [b for b in real[2].detect(image) if area.contains(b.center)]
            assert left == [], (
                f"{path.name} at {width} px: stranger detectable in the stored {name}"
            )
        if beside:
            assert frame.keeper_visible, f"{path.name}: the keeper next to the stranger was blurred"
        checked += 1
    if width <= 250:
        assert checked >= 5, f"only {checked} synthetic faces were stored and checked"


def test_real_small_copies_of_the_keeper_are_blurred(real) -> None:
    """Small copies (10-40 px) of the keeper's own face pasted on the wall: too small to be
    compared, so they are blurred even though they show the keeper."""
    image = _read(FACES_DIR / ENROL[0])
    main = _main_face(real, image)
    face_crop = image[main.y : main.y + main.h, main.x : main.x + main.w].copy()
    x, pasted = 40, []
    for target in (16, 24, 40):
        h = round(face_crop.shape[0] * target / face_crop.shape[1])
        image[40 : 40 + h, x : x + target] = cv2.resize(
            face_crop, (target, h), interpolation=cv2.INTER_AREA
        )
        pasted.append(Box(x, 40, target, h))
        x += target + 80
    before = real[2].detect(from_jpeg(to_jpeg(image, 95)))
    assert any(any(p.contains(b.center) for p in pasted) for b in before), (
        "no pasted copy detected: void"
    )
    outcome = _store(real, image)
    if outcome is None:
        return  # dropped by the re-check: nothing stored
    left = real[2].detect(outcome[0])
    assert not [b for b in left if any(p.contains(b.center) for p in pasted)]


def test_the_model_gets_the_keeper_name_as_text_and_strangers_are_not_named() -> None:
    from datetime import UTC, datetime

    from app.assistant.llm.base import Context, Evidence
    from app.assistant.llm.mock import MockProvider
    from app.assistant.prompts import SYSTEM, describe_frames

    now = datetime.now(UTC)
    image = BlurredJpeg.from_live_blurred(b"x")
    with_keeper = Evidence(image=image, kind="live", captured_at=now, age_s=0.5, keeper="Jason")
    without = Evidence(image=image, kind="live", captured_at=now, age_s=0.5, labels=("person",))
    assert 'Known person: "Jason"' in describe_frames([with_keeper], "en")
    assert "Known person" not in describe_frames([without], "en")
    assert 'call anyone else "a person"' in SYSTEM
    answer = asyncio.run(
        MockProvider().answer("who is there", "en", [with_keeper], Context("now", False))
    )
    assert answer.text.startswith("Jason is in front of you.")
    stranger = asyncio.run(
        MockProvider().answer("who is there", "en", [without], Context("now", False))
    )
    assert "Jason" not in stranger.text
