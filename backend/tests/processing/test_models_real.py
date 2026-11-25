"""The real enrichment models (EasyOCR, CLIP) — skipped when their weights are not downloaded —
and the DEVICE setting, which both must honour so the GPU laptop needs no code change.

Scene photos: put pictures in `tests/fixtures/scenes/` (git-ignored) with a `ground_truth.json`
next to them that maps each file name to the texts visible in it, for example

    {"door.jpg": ["Salle 204", "EXIT"], "poster.jpg": ["Good software takes time"]}

Those tests skip while the folder is empty.
"""

import json
import re
import unicodedata
from pathlib import Path

import cv2
import numpy as np
import pytest

from app.core.config import REPO_ROOT, Settings
from app.processing.loader import load_enrichers
from tests.processing.helpers import sharp_image, to_jpeg

SCENES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "scenes"
TRUTH_FILE = SCENES_DIR / "ground_truth.json"
SCENE_PHOTOS = sorted(
    p for p in SCENES_DIR.glob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png"}
)


def normalise(text: str) -> str:
    """Lower case, no accents, single spaces — so 'Entrée' matches 'ENTREE'."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", plain.lower()).strip()


def words_found(expected: list[str], read: list[str]) -> tuple[int, int]:
    """(expected words found in the text read, expected words in total)."""
    seen = set(normalise(" ".join(read)).split())
    wanted = [word for line in expected for word in normalise(line).split()]
    return sum(word in seen for word in wanted), len(wanted)


# ------------------------------------------------------------------ DEVICE (no weights needed)


@pytest.mark.parametrize(("device", "gpu"), [("cpu", False), ("cuda", True)])
def test_easyocr_honours_the_device_setting(tmp_path, monkeypatch, device, gpu) -> None:
    import easyocr

    from app.processing.ocr import REQUIRED_FILES, EasyOcrReader

    for name in REQUIRED_FILES:
        (tmp_path / name).write_bytes(b"x")
    calls: list[dict] = []

    class FakeReader:
        def __init__(self, languages, **kwargs) -> None:
            calls.append({"languages": languages, **kwargs})

    monkeypatch.setattr(easyocr, "Reader", FakeReader)
    EasyOcrReader(tmp_path, ["en", "fr"], device, 0.4)
    assert calls[0]["gpu"] is gpu
    assert calls[0]["languages"] == ["en", "fr"]
    assert calls[0]["download_enabled"] is False  # never downloads at runtime
    assert calls[0]["model_storage_directory"] == str(tmp_path)


@pytest.mark.parametrize("device", ["cpu", "cuda"])
def test_clip_honours_the_device_setting(tmp_path, monkeypatch, device) -> None:
    import sentence_transformers

    from app.retrieval.embeddings import ClipImageEmbedder

    (tmp_path / "0_CLIPModel").mkdir()
    (tmp_path / "0_CLIPModel" / "model.safetensors").write_bytes(b"x")
    calls: list[dict] = []

    class FakeModel:
        def __init__(self, path, **kwargs) -> None:
            calls.append({"path": path, **kwargs})

    monkeypatch.setattr(sentence_transformers, "SentenceTransformer", FakeModel)
    embedder = ClipImageEmbedder(tmp_path, device, "clip-ViT-B-32")
    assert calls[0]["device"] == device and calls[0]["local_files_only"] is True
    assert embedder.model_name == "clip-ViT-B-32"


def test_missing_weights_are_reported_not_fatal() -> None:
    enrichers = load_enrichers(Settings(_env_file=None, models_dir="models/none"))
    assert enrichers.reader is None and enrichers.embedder is None
    assert enrichers.loaded() == {"easyocr": False, "clip": False}
    assert set(enrichers.errors) == {"easyocr", "clip"}


# ------------------------------------------------------------------ real models


@pytest.fixture(scope="module")
def enrichers():
    return load_enrichers(Settings(_env_file=None))


def test_easyocr_reads_printed_text(enrichers) -> None:
    if enrichers.reader is None:
        pytest.skip(f"EasyOCR weights not available: {enrichers.errors.get('easyocr')}")
    image = np.full((360, 900, 3), 235, np.uint8)
    cv2.putText(image, "EXIT 204", (40, 150), cv2.FONT_HERSHEY_SIMPLEX, 3.2, (20, 20, 20), 8)
    cv2.putText(image, "Sortie", (40, 300), cv2.FONT_HERSHEY_SIMPLEX, 3.0, (20, 20, 20), 7)

    lines = enrichers.reader.read(image)
    read = [line.text for line in lines]
    found, total = words_found(["EXIT 204", "Sortie"], read)
    assert found == total, read
    assert all(line.confidence >= 0.4 for line in lines)  # the keep threshold
    box = lines[0].box
    assert 0 <= box.x < 900 and 0 <= box.y < 360 and box.w > 0 and box.h > 0

    assert enrichers.reader.read(np.full((200, 300, 3), 128, np.uint8)) == []  # no text


def test_clip_gives_a_normalised_512_dimensional_embedding(enrichers) -> None:
    if enrichers.embedder is None:
        pytest.skip(f"CLIP weights not available: {enrichers.errors.get('clip')}")
    first = np.array(enrichers.embedder.embed_jpeg(to_jpeg(sharp_image(seed=1))))
    again = np.array(enrichers.embedder.embed_jpeg(to_jpeg(sharp_image(seed=1))))
    text_image = np.full((360, 640, 3), 235, np.uint8)
    cv2.putText(text_image, "EXIT", (60, 220), cv2.FONT_HERSHEY_SIMPLEX, 5, (20, 20, 20), 12)
    other = np.array(enrichers.embedder.embed_jpeg(to_jpeg(text_image)))

    assert first.shape == (512,)
    assert np.linalg.norm(first) == pytest.approx(1.0, abs=1e-3)
    assert float(first @ again) == pytest.approx(1.0, abs=1e-4)  # same picture, same vector
    assert float(first @ other) < 0.95  # a different picture is further away


# ------------------------------------------------------------------ scene photos


def test_scene_fixtures_are_present() -> None:
    if not SCENE_PHOTOS:
        pytest.skip(f"no photos in {SCENES_DIR} — the scene OCR check did NOT run")
    assert TRUTH_FILE.is_file(), f"add {TRUTH_FILE.name} next to the photos (see this file's top)"
    truth = json.loads(TRUTH_FILE.read_text(encoding="utf-8"))
    unknown = sorted(set(truth) - {p.name for p in SCENE_PHOTOS})
    assert not unknown, f"ground_truth.json lists files that are not in the folder: {unknown}"


# Word recall over all scene photos must not drop below this (measured Nov 25: 60/85 = 71 %).
# Signs behind glass with reflections read nothing at all, so a per-photo minimum would only
# fail on known hard cases; the per-photo numbers are in eval/results (scripts/evaluate.py).
SCENE_RECALL_FLOOR = 0.65


def test_ocr_reads_the_listed_text_of_the_scene_photos(enrichers) -> None:
    if not SCENE_PHOTOS or not TRUTH_FILE.is_file():
        pytest.skip(f"no scene photos with a ground_truth.json in {SCENES_DIR}")
    if enrichers.reader is None:
        pytest.skip("EasyOCR weights not available")
    truth = json.loads(TRUTH_FILE.read_text(encoding="utf-8"))
    found_all = total_all = 0
    report = []
    for photo in SCENE_PHOTOS:
        expected = truth.get(photo.name)
        if not expected:
            continue
        image = cv2.imdecode(np.frombuffer(photo.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        assert image is not None, photo.name
        read = [line.text for line in enrichers.reader.read(image)]
        found, total = words_found(expected, read)
        found_all, total_all = found_all + found, total_all + total
        report.append(f"{photo.name[:12]} {found}/{total}")
    assert total_all, "ground_truth.json lists no text for the photos in the folder"
    recall = found_all / total_all
    assert recall >= SCENE_RECALL_FLOOR, f"word recall {recall:.0%} < floor: {report}"


def test_helpers_for_the_ground_truth_comparison() -> None:
    assert normalise("  Entr\u00e9e \u2014 SALLE 204 ") == "entree salle 204"
    assert words_found(["Salle 204", "Entrée"], ["SALLE", "204", "sortie"]) == (2, 3)
    assert (REPO_ROOT / "backend" / "tests").is_dir()
