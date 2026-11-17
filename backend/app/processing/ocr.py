"""Text reading (OCR) with EasyOCR, English and French.

Runs in the enrichment stage on the enhanced, UNBLURRED picture, which exists only in memory:
the text and its boxes are stored, the picture is not (CLAUDE.md rule 3).

EasyOCR's Latin-script model reads English and French with one recognizer and does not say
which language a line is in. `language` is therefore set to "fr" only when the text contains
characters that English does not use (é, è, ç, œ, ...); otherwise it is left empty.

Fully offline: the two model files come from models/download_models.py and nothing is
downloaded at runtime. Honours DEVICE (cpu | cuda).

Blocking, CPU/GPU-bound code: call it from the enrichment worker thread.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from app.processing.faces import Box

FRENCH_ONLY = re.compile(r"[àâæçéèêëîïôœùûüÿÀÂÆÇÉÈÊËÎÏÔŒÙÛÜŸ]")
REQUIRED_FILES = ("craft_mlt_25k.pth", "latin_g2.pth")


@dataclass(frozen=True, slots=True)
class TextBox:
    text: str
    confidence: float
    box: Box
    language: str | None  # "fr" when French-only characters are present, else None


class TextReader(Protocol):
    def read(self, image_bgr: np.ndarray) -> list[TextBox]:
        """Text lines in the picture. MUST raise on failure (the frame is then kept without
        text and the failed step is recorded)."""
        ...


def guess_language(text: str) -> str | None:
    return "fr" if FRENCH_ONLY.search(text) else None


class EasyOcrReader:
    def __init__(
        self, model_dir: Path, languages: list[str], device: str, min_confidence: float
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

    def read(self, image_bgr: np.ndarray) -> list[TextBox]:
        results = self._reader.readtext(image_bgr)  # [(4 corner points, text, confidence), ...]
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
