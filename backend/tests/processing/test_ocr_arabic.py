"""Arabic OCR (0.13.1): a second EasyOCR recognizer on the boxes the first pass found, only while
the phone's language is Arabic, off by default (ARABIC_OCR_ENABLED). The real model is checked
on 3 synthetic Arabic signs (eval/synthetic/ar_*.jpg) and must not change the French signs."""

import asyncio
import json

import cv2
import numpy as np
import pytest

from app.core.config import REPO_ROOT, Settings
from app.core.events import EventBus
from app.processing.faces import Box
from app.processing.ocr import TextBox, guess_language, merge_arabic, read_downscaled
from app.workers.enrichment import EnrichmentQueue
from tests.processing.helpers import MemorySink
from tests.processing.test_enrichment import FakeEmbedder, job, until

SYNTHETIC = REPO_ROOT / "eval" / "synthetic"
CORNERS = [[0, 0], [100, 0], [100, 30], [0, 30]]


def test_arabic_text_is_marked_arabic() -> None:
    assert guess_language("مخرج الطوارئ") == "ar"
    assert guess_language("Sortie de secours") is None
    assert guess_language("Défense de fumer") == "fr"


def test_the_arabic_reading_replaces_the_latin_one_only_when_it_is_better() -> None:
    other = [[200, 0], [300, 0], [300, 30], [200, 30]]
    latin = [(CORNERS, "Esic", 0.40), (other, "EXIT", 0.95)]
    arabic = [(CORNERS, "ممنوع", 0.80), (other, "مخرج", 0.50)]
    merged = merge_arabic(latin, arabic, 0.4)
    assert merged == [(CORNERS, "ممنوع", 0.80), (other, "EXIT", 0.95)]
    # Latin letters from the Arabic model never replace anything; nor a weak Arabic reading
    assert merge_arabic([(CORNERS, "EXIT", 0.5)], [(CORNERS, "EX1T", 0.9)], 0.4)[0][1] == "EXIT"
    assert merge_arabic([(CORNERS, "x", 0.2)], [(CORNERS, "مخرج", 0.3)], 0.4)[0][1] == "x"


class FakeReader:
    has_arabic = True
    last_arabic_ms = 12.0

    def __init__(self) -> None:
        self.calls: list[bool] = []

    def read(self, image_bgr: np.ndarray, arabic: bool = False) -> list[TextBox]:
        self.calls.append(arabic)
        text = "مخرج" if arabic else "EXIT"
        return [TextBox(text, 0.9, Box(1, 1, 10, 5), guess_language(text))]


def test_read_downscaled_passes_the_arabic_choice_on() -> None:
    reader = FakeReader()
    image = np.zeros((100, 200, 3), np.uint8)
    read_downscaled(reader, image, 0)
    read_downscaled(reader, image, 0, arabic=True)
    assert reader.calls == [False, True]


@pytest.mark.parametrize("wanted", [False, True])
def test_the_arabic_pass_runs_only_while_the_phone_is_in_arabic(wanted: bool) -> None:
    async def run():
        sink, bus = MemorySink(), EventBus()
        reader = FakeReader()
        queue = EnrichmentQueue(reader, FakeEmbedder(), sink, bus, 4)
        queue.arabic_wanted = lambda: wanted
        queue.start()
        queue.submit(job())
        await until(lambda: queue.processed == 1)
        await queue.stop()
        return reader, sink

    reader, sink = asyncio.run(run())
    assert reader.calls == [wanted]
    ocr = next(e for e in sink.events if e.step == "ocr")
    if wanted:
        assert ocr.detail["arabic"] is True and ocr.detail["arabic_ms"] == 12.0
        assert ocr.detail["arabic_texts"] == 1
    else:
        assert "arabic" not in ocr.detail


def test_off_by_default() -> None:
    assert Settings(_env_file=None).arabic_ocr_enabled is False


# ------------------------------------------------------------------ the real model


@pytest.fixture(scope="module")
def reader():
    from app.processing.ocr import EasyOcrReader

    settings = Settings(_env_file=None)
    model_dir = REPO_ROOT / settings.models_dir / settings.ocr_models_subdir
    try:
        return EasyOcrReader(
            model_dir,
            settings.ocr_languages,
            "cpu",
            settings.thresholds.ocr_keep_confidence,
            arabic=True,
        )
    except FileNotFoundError as exc:
        pytest.skip(f"EasyOCR models not available: {exc}")


def _words(text: str) -> list[str]:
    from scripts.eval_metrics import words

    return words(text)


def test_real_arabic_signs_word_recall(reader) -> None:
    truth = json.loads((SYNTHETIC / "ground_truth.json").read_text(encoding="utf-8"))
    names = sorted(n for n in truth if n.startswith("ar_"))
    if len(names) < 3:
        pytest.skip("run eval/make_synthetic_signs.py first")
    found = total = 0
    for name in names:
        lines = read_downscaled(reader, cv2.imread(str(SYNTHETIC / name)), 960, arabic=True)
        got = set(_words(" ".join(line.text for line in lines)))
        want = _words(" ".join(truth[name]))
        found += sum(word in got for word in want)
        total += len(want)
        assert any(line.language == "ar" for line in lines), name
    # Measured Nov 30: 5 of 6 words (ممنوع read as Latin "Esic").
    assert found / total >= 0.8, f"word recall {found}/{total}"


@pytest.mark.parametrize("name", ["fr_sortie_de_secours.jpg", "fr_defense_de_fumer.jpg"])
def test_real_french_signs_are_not_changed_by_the_arabic_pass(reader, name: str) -> None:
    image = cv2.imread(str(SYNTHETIC / name))
    if image is None:
        pytest.skip("synthetic signs missing")
    plain = [line.text for line in read_downscaled(reader, image, 960)]
    with_arabic = [line.text for line in read_downscaled(reader, image, 960, arabic=True)]
    assert with_arabic == plain
