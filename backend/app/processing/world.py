"""YOLO-World on keyframes (0.13.0): doors, stairs, paper, signs and poles.

The model is Ultralytics YOLO-World v2 small with its vocabulary set offline
(models/make_world_model.py): several wordings per label, plus background prompts that are
never reported, because the small model's scores depend on the whole vocabulary. No CLIP text
encoder loads at runtime.

Runs only on stored keyframes (about once a second), on the stored, face-blurred image, in its
own worker (workers/world.py) — never on the live pictures.

Known limits (measured Nov 30 on Commons photos and the office scene photos): glass doors are
not detected (Gemini answers about them when asked); paper scores under the 0.2 threshold on
the test photos; "stairs" alone scores ~0, so "steps" / "staircase" carry the label. The next
step to try is YOLOE-11s (not tried: its text encoder is a 600 MB download).

Blocking, CPU-bound code: call it from the world worker's thread.
"""

import os
import threading
from pathlib import Path

import numpy as np

from app.processing.faces import Box, Detection

# Must match models/make_world_model.py PROMPTS + BACKGROUND (background prompts map to None).
PROMPT_LABEL: dict[str, str | None] = {
    "door": "door",
    "wooden door": "door",
    "front door": "door",
    "steps": "stairs",
    "staircase": "stairs",
    "stairs": "stairs",
    "sheet of paper": "paper",
    "document": "paper",
    "pole": "pole",
    "sign": "sign",
    "wall": None,
    "window": None,
    "floor": None,
    "ceiling": None,
    "table": None,
    "tree": None,
}
LABELS = ("door", "stairs", "paper", "pole", "sign")


def merge_same_label(found: list[Detection], iou: float = 0.5) -> list[Detection]:
    """Several wordings can find the same object ("door" and "wooden door"): keep the most
    confident box of each label where boxes overlap."""
    kept: list[Detection] = []
    for item in sorted(found, key=lambda d: -d.confidence):
        if all(k.label != item.label or k.box.iou(item.box) < iou for k in kept):
            kept.append(item)
    return kept


class WorldDetector:
    def __init__(self, model_path: Path, min_confidence: float, imgsz: int = 640) -> None:
        if not model_path.is_file():
            raise FileNotFoundError(f"YOLO-World model not found: {model_path}")
        os.environ.setdefault("YOLO_OFFLINE", "1")  # never download anything at runtime
        from ultralytics import YOLO

        self._model = YOLO(str(model_path))
        names = self._model.names
        self._labels = {int(i): PROMPT_LABEL.get(str(n)) for i, n in names.items()}
        unknown = [str(n) for n in names.values() if str(n) not in PROMPT_LABEL]
        if unknown:
            raise ValueError(f"YOLO-World vocabulary does not match PROMPT_LABEL: {unknown}")
        self._min = min_confidence
        self._imgsz = imgsz
        self._lock = threading.Lock()

    def detect(self, image_bgr: np.ndarray) -> list[Detection]:
        """Labelled detections at or above the minimum confidence (background prompts
        dropped, wordings of one label merged). Raises on failure."""
        with self._lock:
            result = self._model.predict(
                image_bgr, imgsz=self._imgsz, conf=self._min, verbose=False
            )[0]
        found: list[Detection] = []
        for xyxy, cls, conf in zip(
            result.boxes.xyxy.tolist(),
            result.boxes.cls.tolist(),
            result.boxes.conf.tolist(),
            strict=True,
        ):
            label = self._labels.get(int(cls))
            if label is None or conf < self._min:
                continue
            x0, y0, x1, y1 = (round(v) for v in xyxy)
            box = Box(x0, y0, max(0, x1 - x0), max(0, y1 - y0), score=round(float(conf), 3))
            found.append(Detection(label, round(float(conf), 3), box))
        return merge_same_label(found)
