"""Text reading (OCR) with EasyOCR, English and French.

Runs in the enrichment stage on the enhanced, UNBLURRED picture, which exists only in memory:
the text and its boxes are stored, the picture is not (CLAUDE.md rule 3).

EasyOCR's Latin-script model reads English and French with one recognizer and does not say
which language a line is in. `language` is therefore set to "fr" only when the text contains
characters that English does not use (é, è, ç, œ, ...); otherwise it is left empty.

Fully offline: the two model files come from models/download_models.py and nothing is
downloaded at runtime. Honours DEVICE (cpu | cuda).

OCR runs on a copy whose long side is at most OCR_MAX_SIDE (960 px by default: about 1.5x
faster than 1280 px with the same words on the office photos); the boxes are scaled back to
the stored image's pixels (`read_downscaled`).

Arabic (0.13.1): a second recognizer, EasyOCR `arabic_g1` (Arabic + English), re-reads the boxes
the first pass already found (text detection is script-agnostic, so it does not run twice).
For each box the Arabic reading replaces the Latin one when it contains Arabic letters, passes
the minimum confidence and is more confident than the Latin reading; it is stored with
`language = "ar"`. Used only while the phone's language is Arabic (`read(..., arabic=True)`).

Blocking, CPU/GPU-bound code: call it from the enrichment worker thread.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from app.processing.faces import Box

FRENCH_ONLY = re.compile(r"[àâæçéèêëîïôœùûüÿÀÂÆÇÉÈÊËÎÏÔŒÙÛÜŸ]")
ARABIC_LETTER = re.compile("[" + chr(0x0621) + "-" + chr(0x064A) + "]")
REQUIRED_FILES = ("craft_mlt_25k.pth", "latin_g2.pth")
ARABIC_FILE = "arabic.pth"


@dataclass(frozen=True, slots=True)
class TextBox:
    text: str
    confidence: float
    box: Box
    language: str | None  # "fr" / "ar" when French-only / Arabic letters are present


class TextReader(Protocol):
    def read(self, image_bgr: np.ndarray, arabic: bool = False) -> list[TextBox]:
        """Text lines in the picture. MUST raise on failure (the frame is then kept without
        text and the failed step is recorded)."""
        ...


def guess_language(text: str) -> str | None:
    if ARABIC_LETTER.search(text):
        return "ar"
    return "fr" if FRENCH_ONLY.search(text) else None


class EasyOcrReader:
    def __init__(
        self,
        model_dir: Path,
        languages: list[str],
        device: str,
        min_confidence: float,
        arabic: bool = False,
    ) -> None:
        missing = [name for name in REQUIRED_FILES if not (model_dir / name).is_file()]
        if missing:
            raise FileNotFoundError(f"EasyOCR models not found in {model_dir}: {missing}")
        import easyocr  # heavy import (torch): only when the model is loaded

        self._reader = easyocr.Reader(
            languages,
            gpu=device == "cuda",  # DEVICE setting: no code change on the GPU laptop
            model_storage_directory=str(model_dir),
            user_network_directory=str(model_dir),
            download_enabled=False,
            verbose=False,
        )
        self._min_confidence = min_confidence
        self._arabic = None
        self.last_arabic_ms: float | None = None  # time of the Arabic pass in the last read
        if arabic:
            if not (model_dir / ARABIC_FILE).is_file():
                raise FileNotFoundError(f"EasyOCR Arabic model not found: {model_dir}")
            # Recognition only: it re-reads the boxes the first reader found.
            self._arabic = easyocr.Reader(
                ["ar", "en"],
                gpu=device == "cuda",
                detector=False,
                model_storage_directory=str(model_dir),
                user_network_directory=str(model_dir),
                download_enabled=False,
                verbose=False,
            )

    @property
    def has_arabic(self) -> bool:
        return self._arabic is not None

    def read(self, image_bgr: np.ndarray, arabic: bool = False) -> list[TextBox]:
        """The same as EasyOCR's `readtext` (detect, then recognize), plus, with `arabic`, the
        Arabic recognizer on the same boxes."""
        import time

        from easyocr.utils import reformat_input

        image, grey = reformat_input(image_bgr)
        horizontal, free = self._reader.detect(image)
        horizontal, free = horizontal[0], free[0]
        latin = self._reader.recognize(grey, horizontal, free)
        self.last_arabic_ms = None
        if not (arabic and self._arabic is not None and (horizontal or free)):
            return self._lines(latin)
        start = time.perf_counter()
        arabic_results = self._arabic.recognize(grey, horizontal, free)
        self.last_arabic_ms = round((time.perf_counter() - start) * 1000, 1)
        return self._lines(merge_arabic(latin, arabic_results, self._min_confidence))

    def _lines(self, results) -> list[TextBox]:
        lines = []
        for corners, text, confidence in results:
            text = str(text).strip()
            if not text or float(confidence) < self._min_confidence:
                continue
            xs = [float(point[0]) for point in corners]
            ys = [float(point[1]) for point in corners]
            box = Box(
                round(min(xs)), round(min(ys)), round(max(xs) - min(xs)), round(max(ys) - min(ys))
            )
            lines.append(TextBox(text, round(float(confidence), 3), box, guess_language(text)))
        return lines


def _key(corners) -> tuple:
    return tuple((round(float(x)), round(float(y))) for x, y in corners)


def merge_arabic(latin: list, arabic: list, min_confidence: float) -> list:
    """Per box (same corners): the Arabic reading when it has Arabic letters, reaches the
    minimum confidence and beats the Latin reading; otherwise the Latin one."""
    by_box = {_key(corners): (corners, text, conf) for corners, text, conf in arabic}
    merged = []
    for corners, text, conf in latin:
        other = by_box.get(_key(corners))
        if (
            other is not None
            and ARABIC_LETTER.search(str(other[1]))
            and float(other[2]) >= min_confidence
            and float(other[2]) > float(conf)
        ):
            merged.append(other)
        else:
            merged.append((corners, text, conf))
    return merged


def read_downscaled(
    reader: TextReader, image_bgr: np.ndarray, max_side: int, arabic: bool = False
) -> list[TextBox]:
    """OCR on a copy whose long side is at most `max_side` (0 = full size); the boxes come back
    in the pixels of `image_bgr`, which has the stored image's size. The copy lives only for
    this call, like the picture it is made from."""
    height, width = image_bgr.shape[:2]
    long_side = max(height, width)
    if max_side <= 0 or long_side <= max_side:
        return reader.read(image_bgr, arabic) if arabic else reader.read(image_bgr)
    scale = max_side / long_side
    small = cv2.resize(
        image_bgr,
        (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    try:
        lines = reader.read(small, arabic) if arabic else reader.read(small)
    finally:
        del small
    back = 1 / scale
    return [
        TextBox(
            line.text,
            line.confidence,
            _scale_box(line.box, back, width, height),
            line.language,
        )
        for line in lines
    ]


def _scale_box(box: Box, factor: float, width: int, height: int) -> Box:
    x = min(width, max(0, round(box.x * factor)))
    y = min(height, max(0, round(box.y * factor)))
    w = min(width - x, max(0, round(box.w * factor)))
    h = min(height - y, max(0, round(box.h * factor)))
    return Box(x, y, w, h)
