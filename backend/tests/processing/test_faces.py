"""Rule 3: no unblurred face is ever stored.

Three groups:
1. logic tests with fake detectors (always run, no model weights needed);
2. the storage-order and "only the pipeline writes" guarantees;
3. real photos: every image in tests/fixtures/faces/ goes through the real pipeline (YuNet at
   the production threshold 0.4 + YOLO), then the STORED image and the STORED thumbnail are
   re-checked with YuNet at the stricter threshold 0.3 — no face may be detectable.
   The folder is git-ignored (consented photos only, local); the tests skip while it is empty.
"""

import asyncio
import re
from pathlib import Path

import numpy as np
import pytest

from app.core.config import REPO_ROOT, Settings
from app.processing import pipeline as pipeline_module
from app.processing.faces import (
    Box,
    YuNetFaceDetector,
    backup_head_boxes,
    blur_faces,
    blur_region,
)
from app.processing.loader import Detectors, load_detectors, weights_path
from tests.processing.helpers import (
    FakeFaces,
    FakePersons,
    FakeRecheck,
    MemoryStorage,
    frame_input,
    from_jpeg,
    make_pipeline,
    sharp_image,
    to_jpeg,
)

FACE = Box(500, 200, 160, 200)
FACES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "faces"
# Left out of every test (Nov 30, Jason): these two may show coworkers, who did not consent.
EXCLUDED_PHOTOS = frozenset({"WIN_20261111_10_02_29_Pro.jpg", "WIN_20261111_10_02_59_Pro.jpg"})
FACE_PHOTOS = sorted(
    p
    for p in FACES_DIR.glob("*")
    if p.suffix.lower() in {".jpg", ".jpeg", ".png"} and p.name not in EXCLUDED_PHOTOS
)
RECHECK_THRESHOLD = 0.3


def _detail(image: np.ndarray, box: Box) -> float:
    """Standard deviation of the pixels in a box: high = detail, low = blurred away."""
    return float(image[box.y : box.y + box.h, box.x : box.x + box.w].std())


# ------------------------------------------------------------------ 1. blur logic


def test_blur_region_removes_detail_and_leaves_the_rest_untouched() -> None:
    original = sharp_image()
    image = original.copy()
    assert blur_region(image, FACE, strength=0.2)
    assert _detail(image, FACE) < _detail(original, FACE) / 5
    untouched = Box(0, 0, 400, 150)
    assert np.array_equal(
        image[: untouched.h, : untouched.w], original[: untouched.h, : untouched.w]
    )


@pytest.mark.parametrize("size", [16, 64, 240, 600])
def test_blur_scales_with_the_face_size(size: int) -> None:
    """A big close-up face must be blurred as thoroughly as a small one: a pattern whose
    features are 1/8 of the box (roughly eyes/mouth on a face) disappears at every size."""
    cell = size // 8
    checker = (np.indices((size, size)) // cell).sum(axis=0) % 2 * 200 + 20
    original = np.full((720, 1280, 3), 128, np.uint8)
    box = Box(100, 60, size, size)
    original[box.y : box.y + size, box.x : box.x + size] = checker[..., None]
    image = original.copy()
    blur_region(image, box, strength=0.2)
    assert _detail(image, box) < _detail(original, box) / 8


def test_blur_region_handles_boxes_partly_or_fully_outside() -> None:
    image = sharp_image(320, 240)
    assert blur_region(image, Box(-50, -50, 120, 120), 0.2)  # clipped to the image
    assert not blur_region(image, Box(1000, 1000, 50, 50), 0.2)
    assert blur_region(image, Box(10, 10, 2, 2), 0.2)  # tiny: flattened


def test_face_boxes_are_padded_by_25_percent() -> None:
    original = sharp_image()
    blurred, regions = blur_faces(
        original, [FACE], [], padding=0.25, head_fraction=0.3, strength=0.2
    )
    assert regions == 1
    assert blurred is not original and np.array_equal(original, sharp_image())  # input kept
    margin = Box(FACE.x - 35, FACE.y, 30, FACE.h)  # inside the 40 px (25 %) padding
    assert _detail(blurred, margin) < _detail(original, margin) / 4
    outside = Box(FACE.x - 140, FACE.y, 60, FACE.h)  # beyond the padding
    assert np.array_equal(
        blurred[outside.y : outside.y + outside.h, outside.x : outside.x + outside.w],
        original[outside.y : outside.y + outside.h, outside.x : outside.x + outside.w],
    )


def test_backup_blurs_the_head_of_a_person_without_a_detected_face() -> None:
    with_face = Box(450, 150, 300, 500)  # contains FACE's centre
    from_behind = Box(900, 100, 200, 500)
    heads = backup_head_boxes([with_face, from_behind], [FACE], head_fraction=0.3)
    assert heads == [Box(900, 100, 200, 150)]

    original = sharp_image()
    blurred, regions = blur_faces(
        original, [FACE], [with_face, from_behind], padding=0.25, head_fraction=0.3, strength=0.2
    )
    assert regions == 2
    assert _detail(blurred, heads[0]) < _detail(original, heads[0]) / 4


# ------------------------------------------------------------------ 2. pipeline guarantees


def test_stored_image_and_thumbnail_are_blurred_and_the_original_is_not_stored() -> None:
    pipeline, storage, sink, _ = make_pipeline(faces=FakeFaces([FACE]))
    original = sharp_image()
    inp = frame_input(original)
    result = asyncio.run(pipeline.ingest(inp))

    assert result.stored and result.frame is not None and result.frame.faces_blurred == 1
    assert len(storage.objects) == 2
    assert inp.jpeg not in storage.objects.values()  # the upload itself is never written
    frame = sink.frames[0]
    stored = from_jpeg(storage.objects[frame.object_key])
    assert _detail(stored, FACE) < _detail(original, FACE) / 4

    thumb = from_jpeg(storage.objects[frame.thumb_key])
    assert max(thumb.shape[:2]) == 320
    scale = thumb.shape[1] / stored.shape[1]
    small_face = Box(*(round(v * scale) for v in (FACE.x, FACE.y, FACE.w, FACE.h)))
    # made from the blurred image: the face area of the thumbnail has no detail either
    assert _detail(thumb, small_face) < 12


def test_nothing_is_written_before_the_blur(monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []
    real_blur = pipeline_module.blur_faces

    def logged_blur(*args, **kwargs):
        log.append("blur")
        return real_blur(*args, **kwargs)

    monkeypatch.setattr(pipeline_module, "blur_faces", logged_blur)
    pipeline, _, _, _ = make_pipeline(
        faces=FakeFaces([FACE], log), persons=FakePersons([], log), storage=MemoryStorage(log)
    )
    assert asyncio.run(pipeline.ingest(frame_input())).stored
    assert log == ["faces", "persons", "blur", "put", "put"]


@pytest.mark.parametrize(
    ("faces", "persons", "reason"),
    [
        (FakeFaces([FACE], fail=True), FakePersons([]), "face_detection_failed"),
        (FakeFaces([FACE]), FakePersons([], fail=True), "person_detection_failed"),
    ],
)
def test_a_raising_detector_stores_nothing(faces, persons, reason: str) -> None:
    pipeline, storage, sink, _ = make_pipeline(faces=faces, persons=persons)
    result = asyncio.run(pipeline.ingest(frame_input()))
    assert not result.stored and result.reason == reason
    assert storage.objects == {} and storage.log == []
    assert sink.frames == []
    assert [e.step for e in sink.events if not e.kept][-1] == "total"  # the drop is recorded


def test_a_failing_blur_stores_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args, **kwargs):
        raise MemoryError("blur failed")

    monkeypatch.setattr(pipeline_module, "blur_faces", broken)
    pipeline, storage, sink, _ = make_pipeline(faces=FakeFaces([FACE]))
    result = asyncio.run(pipeline.ingest(frame_input()))
    assert not result.stored and result.reason == "pipeline_error"
    assert storage.objects == {} and sink.frames == []


@pytest.mark.parametrize(
    "detectors",
    [
        Detectors(faces=None, persons=FakePersons([]), recheck=FakeRecheck()),
        Detectors(faces=FakeFaces([]), persons=None, recheck=FakeRecheck()),
        Detectors(faces=FakeFaces([]), persons=FakePersons([]), recheck=None),
        Detectors(faces=None, persons=None),
    ],
)
def test_without_both_detectors_nothing_is_stored(detectors: Detectors) -> None:
    pipeline, storage, sink, _ = make_pipeline(detectors=detectors)
    result = asyncio.run(pipeline.ingest(frame_input()))
    assert not result.stored and result.reason == "detectors_unavailable"
    assert storage.objects == {} and sink.frames == []


# ------------------------------------------------------------------ re-check pass

MISSED = Box(900, 100, 60, 70)  # a face the first detection did not report


def test_recheck_blurs_a_face_found_in_the_image_about_to_be_stored() -> None:
    recheck = FakeRecheck([[MISSED]])
    pipeline, storage, sink, _ = make_pipeline(faces=FakeFaces([FACE]), recheck=recheck)
    original = sharp_image()
    result = asyncio.run(pipeline.ingest(frame_input(original)))

    assert result.stored and result.frame is not None
    assert result.frame.faces_blurred == 2  # first pass + one added by the re-check
    assert recheck.calls == 2  # found once, then clean
    frame = sink.frames[0]
    stored = from_jpeg(storage.objects[frame.object_key])
    assert _detail(stored, MISSED) < _detail(original, MISSED) / 4
    assert frame.size_bytes == len(storage.objects[frame.object_key])
    # the thumbnail comes from the final image: the added region is blurred there too
    thumb = from_jpeg(storage.objects[frame.thumb_key])
    scale = thumb.shape[1] / stored.shape[1]
    small = Box(*(round(v * scale) for v in (MISSED.x, MISSED.y, MISSED.w, MISSED.h)))
    assert _detail(thumb, small) < 12
    step = next(e for e in sink.events if e.step == "recheck")
    items = step.detail.pop("items")
    assert step.kept and step.detail == {"rounds": 1, "regions_added": 1}
    assert [(i["source"], i["round"]) for i in items] == [("recheck", 1)]
    assert step.duration_ms is not None


def test_recheck_uses_at_most_two_rounds_then_stores_if_clean() -> None:
    recheck = FakeRecheck([[MISSED], [Box(40, 40, 30, 30)]])
    pipeline, _, sink, _ = make_pipeline(recheck=recheck)
    result = asyncio.run(pipeline.ingest(frame_input()))
    assert result.stored and recheck.calls == 3
    step = next(e for e in sink.events if e.step == "recheck")
    items = step.detail.pop("items")
    assert step.detail == {"rounds": 2, "regions_added": 2}
    assert [(i["source"], i["round"]) for i in items] == [("recheck", 1), ("recheck", 2)]


def test_a_face_still_detected_after_round_two_drops_the_frame() -> None:
    recheck = FakeRecheck([[MISSED], [MISSED], [MISSED], [MISSED]])
    pipeline, storage, sink, _ = make_pipeline(faces=FakeFaces([FACE]), recheck=recheck)
    result = asyncio.run(pipeline.ingest(frame_input()))
    assert not result.stored and result.reason == "face_recheck_failed"
    assert recheck.calls == 3  # initial check + one after each of the 2 rounds
    assert storage.objects == {} and storage.log == [] and sink.frames == []
    step = next(e for e in sink.events if e.step == "recheck")
    assert step.kept is False
    items = step.detail.pop("items")
    assert step.detail == {"rounds": 2, "regions_added": 2, "remaining": 1}
    assert [i["round"] for i in items] == [1, 2]


def test_a_raising_recheck_detector_stores_nothing() -> None:
    pipeline, storage, sink, _ = make_pipeline(recheck=FakeRecheck(fail=True))
    result = asyncio.run(pipeline.ingest(frame_input()))
    assert not result.stored and result.reason == "face_recheck_failed"
    assert storage.objects == {} and sink.frames == []


def test_recheck_looks_at_the_decoded_jpeg_that_gets_stored() -> None:
    seen: list[np.ndarray] = []

    class Recording(FakeRecheck):
        def detect(self, image_bgr: np.ndarray) -> list[Box]:
            seen.append(image_bgr.copy())
            return super().detect(image_bgr)

    pipeline, storage, sink, _ = make_pipeline(faces=FakeFaces([FACE]), recheck=Recording())
    assert asyncio.run(pipeline.ingest(frame_input())).stored
    stored = from_jpeg(storage.objects[sink.frames[0].object_key])
    assert len(seen) == 1 and np.array_equal(seen[0], stored)


def test_the_pipeline_is_the_only_code_that_writes_to_object_storage() -> None:
    """Uploads and server-side sampling must both go through FramePipeline: no other module
    may call the storage write methods."""
    app_dir = REPO_ROOT / "backend" / "app"
    allowed = {app_dir / "processing" / "pipeline.py", app_dir / "storage" / "s3.py"}
    writes = re.compile(r"\.(put_bytes|put_object|upload_file|upload_fileobj)\(")
    offenders = [
        str(path.relative_to(app_dir))
        for path in app_dir.rglob("*.py")
        if path not in allowed and writes.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
    source = (app_dir / "processing" / "pipeline.py").read_text(encoding="utf-8")
    assert len(writes.findall(source)) == 2  # image + thumbnail, both inside _store


# ------------------------------------------------------------------ 3. real photos


@pytest.fixture(scope="module")
def real() -> tuple[Settings, Detectors, YuNetFaceDetector]:
    settings = Settings(_env_file=None)
    detectors = load_detectors(settings)
    if not detectors.ready:
        pytest.skip(f"model weights not available: {detectors.errors}")
    strict = YuNetFaceDetector(
        weights_path(settings, settings.yunet_model), score_threshold=RECHECK_THRESHOLD
    )
    return settings, detectors, strict


def test_face_fixtures_are_present() -> None:
    """Visible reminder in the test report while the real-photo check cannot run."""
    if not FACE_PHOTOS:
        pytest.skip(f"no photos in {FACES_DIR} — the real-face check below did NOT run")


@pytest.mark.parametrize("photo", FACE_PHOTOS, ids=lambda p: p.name)
def test_no_stored_image_contains_a_detectable_face(photo: Path, real) -> None:
    settings, detectors, strict = real
    original = from_jpeg(to_jpeg(_read(photo), 95))
    assert strict.detect(original), f"{photo.name}: no face found in the ORIGINAL (bad fixture)"

    # Thresholds wide open: this test is about the blur, not about photo quality.
    lenient = settings.model_copy(deep=True)
    lenient.thresholds.blur_min_laplacian_var = 0
    lenient.thresholds.brightness_min, lenient.thresholds.brightness_max = 0, 255
    pipeline, storage, sink, _ = make_pipeline(detectors=detectors, settings=lenient)
    result = asyncio.run(pipeline.ingest(frame_input(original)))

    assert result.stored, result.reason
    assert result.frame is not None and result.frame.faces_blurred >= 1
    frame = sink.frames[0]
    for name, key in (("image", frame.object_key), ("thumbnail", frame.thumb_key)):
        left = strict.detect(from_jpeg(storage.objects[key]))
        assert left == [], f"{photo.name}: face still detectable in the stored {name}: {left}"


@pytest.mark.parametrize("widths", [(10, 16, 24)])
def test_small_copies_of_a_face_in_the_background_are_not_stored_detectable(widths, real) -> None:
    """Small faces far from the camera (posters, people in the distance): downscaled copies of
    the photo's own main face are pasted into its background at 10, 16 and 24 px wide. Whatever
    the first pass misses, the stored image and thumbnail must pass the re-check threshold."""
    if not FACE_PHOTOS:
        pytest.skip(f"no photos in {FACES_DIR}")
    import cv2

    settings, detectors, strict = real
    photo = FACE_PHOTOS[0]
    image = from_jpeg(to_jpeg(_read(photo), 95))
    height, width = image.shape[:2]
    found = detectors.faces.detect(image)
    assert found, f"{photo.name}: no face found (bad fixture)"
    main = max(found, key=lambda b: b.area).clipped(width, height)
    face = image[main.y : main.y + main.h, main.x : main.x + main.w].copy()

    # Paste along the top edge, away from the main face (which sits lower in these photos).
    x = 60
    pasted: dict[int, Box] = {}
    for target in widths:
        small_h = max(1, round(face.shape[0] * target / face.shape[1]))
        small = cv2.resize(face, (target, small_h), interpolation=cv2.INTER_AREA)
        assert main.y > 40 + small_h or x + target < main.x, "paste area overlaps the main face"
        image[40 : 40 + small_h, x : x + target] = small
        pasted[target] = Box(x, 40, target, small_h)
        x += target + 80

    # The test is only meaningful if the detector really sees pasted copies in the UNBLURRED
    # composite — checked on the exact JPEG the pipeline receives. (Measured on these fixtures:
    # the 16 and 24 px copies are detected at 0.3, the 10 px one is not.)
    upload = to_jpeg(image)
    before = strict.detect(from_jpeg(upload))
    detected = [w for w, box in pasted.items() if any(box.contains(f.center) for f in before)]
    assert detected, f"no pasted copy {widths} is detected at 0.3 before blurring: test is void"

    lenient = settings.model_copy(deep=True)
    lenient.thresholds.blur_min_laplacian_var = 0
    lenient.thresholds.brightness_min, lenient.thresholds.brightness_max = 0, 255
    pipeline, storage, sink, _ = make_pipeline(detectors=detectors, settings=lenient)
    result = asyncio.run(pipeline.ingest(frame_input(jpeg=upload)))

    assert result.stored, result.reason
    assert result.frame is not None
    assert result.frame.faces_blurred >= 1 + len(detected)  # main face + the detected copies
    frame = sink.frames[0]
    for name, key in (("image", frame.object_key), ("thumbnail", frame.thumb_key)):
        left = strict.detect(from_jpeg(storage.objects[key]))
        assert left == [], f"face still detectable in the stored {name}: {left}"


def _read(path: Path) -> np.ndarray:
    import cv2

    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    assert image is not None, f"cannot read {path}"
    longest = max(image.shape[:2])
    if longest > 1920:  # phone photos: bring down to roughly the stream's resolution
        scale = 1280 / longest
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return image
