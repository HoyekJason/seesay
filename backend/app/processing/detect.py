"""Object detection with Ultralytics YOLO (nano model by default, `YOLO_MODEL`).

In the keyframe module it is used for one thing: `person` boxes, so the head area of people
whose face was not detected can be blurred (rule 3 backup). General object detection for the
answers comes with a later module and reuses this class.

Ultralytics is kept fully offline: no update checks, no auto-install of packages, no analytics,
no weight downloads — weights come from models/download_models.py only.

Blocking, CPU/GPU-bound code: call it from the analysis worker thread.
"""

import os
import threading
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from app.processing.faces import Box

# Must be set before `ultralytics` is imported (read once at import time).
os.environ.setdefault("YOLO_OFFLINE", "true")
os.environ.setdefault("YOLO_AUTOINSTALL", "false")


@dataclass(frozen=True, slots=True)
class Detection:
    label: str
    confidence: float
    box: Box


class ObjectDetector(Protocol):
    def detect(
        self, image_bgr: np.ndarray, labels: Collection[str] | None = None
    ) -> list[Detection]:
        """Detections, optionally limited to some labels. MUST raise on failure."""
        ...


class YoloDetector:
    def __init__(self, weights_path: Path, device: str, confidence: float) -> None:
        if not weights_path.is_file():
            raise FileNotFoundError(f"YOLO weights not found: {weights_path}")
        from ultralytics import YOLO  # heavy import (torch): only when the model is loaded
        from ultralytics.utils import SETTINGS

        if SETTINGS.get("sync"):
            SETTINGS.update({"sync": False})  # no analytics / hub sync
        self._model = YOLO(str(weights_path), task="detect")
        self._device = device
        self._confidence = confidence
        self._names: dict[int, str] = dict(self._model.names)
        self._ids = {name: idx for idx, name in self._names.items()}
        self._lock = threading.Lock()  # one model instance must not predict in two threads

    def detect(
        self, image_bgr: np.ndarray, labels: Collection[str] | None = None
    ) -> list[Detection]:
        classes = None
        if labels is not None:
            unknown = [label for label in labels if label not in self._ids]
            if unknown:
                raise ValueError(f"labels not in the model: {unknown}")
            classes = [self._ids[label] for label in labels]
        with self._lock:
            result = self._model.predict(
                image_bgr,
                classes=classes,
                conf=self._confidence,
                device=self._device,
                verbose=False,
            )[0]
        detections = []
        for (x0, y0, x1, y1), conf, cls in zip(
            result.boxes.xyxy.tolist(),
            result.boxes.conf.tolist(),
            result.boxes.cls.tolist(),
            strict=True,
        ):
            box = Box(round(x0), round(y0), round(x1 - x0), round(y1 - y0))
            detections.append(Detection(self._names[int(cls)], float(conf), box))
        return detections
