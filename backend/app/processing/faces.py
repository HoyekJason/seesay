"""Face detection (to blur, never to recognise) and the blur itself — CLAUDE.md rule 3.

- `YuNetFaceDetector` wraps OpenCV's `cv2.FaceDetectorYN`. It answers one question only:
  "where are faces?". No embeddings, no identities, nothing is kept about a face.
- `blur_faces` blurs every detected face (box padded by 25 % on each side) and, as a backup,
  the head area (top ~30 %) of every YOLO `person` box that has no detected face inside —
  people seen from behind, in profile or too small for the face detector.

The blur kernel scales with the region: the Gaussian sigma is a fraction of the region's long
side, so a large close-up face is blurred as thoroughly as a small distant one.

Blocking, CPU-bound code: call it from the analysis worker thread.
"""

import math
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np


@dataclass(frozen=True, slots=True)
class Box:
    """Axis-aligned rectangle in pixels (x, y = top-left corner). `score` is the detector's
    confidence when the box came from one (YuNet face score, YOLO confidence); it is not part
    of equality and is dropped by `padded` / `clipped`."""

    x: int
    y: int
    w: int
    h: int
    score: float | None = field(default=None, compare=False)

    @property
    def area(self) -> int:
        return max(0, self.w) * max(0, self.h)

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2

    def contains(self, point: tuple[float, float]) -> bool:
        px, py = point
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h

    def padded(self, fraction: float) -> "Box":
        """Grow by `fraction` of the width/height on every side."""
        dx, dy = round(self.w * fraction), round(self.h * fraction)
        return Box(self.x - dx, self.y - dy, self.w + 2 * dx, self.h + 2 * dy)

    def clipped(self, width: int, height: int) -> "Box":
        x0, y0 = max(0, self.x), max(0, self.y)
        x1, y1 = min(width, self.x + self.w), min(height, self.y + self.h)
        return Box(x0, y0, max(0, x1 - x0), max(0, y1 - y0))

    def iou(self, other: "Box") -> float:
        x0, y0 = max(self.x, other.x), max(self.y, other.y)
        x1 = min(self.x + self.w, other.x + other.w)
        y1 = min(self.y + self.h, other.y + other.h)
        inter = max(0, x1 - x0) * max(0, y1 - y0)
        union = self.area + other.area - inter
        return inter / union if union else 0.0


@dataclass(frozen=True, slots=True)
class Detection:
    """One object found by the object detector (YOLO), in image pixels."""

    label: str
    confidence: float
    box: Box


@dataclass(frozen=True, slots=True)
class FrameDetections:
    """Face and person boxes found in ONE specific picture, in that picture's pixels.

    Produced by the live privacy filter (faces at the re-check threshold) and reused by the
    storage pipeline for the very same picture, so the detectors run once per picture instead
    of twice. `width` / `height` identify the picture's size: boxes are never applied to an
    image of another size."""

    faces: tuple[Box, ...]
    persons: tuple[Box, ...]
    width: int
    height: int
    # Every object of the same single YOLO inference (all classes, persons included).
    objects: tuple[Detection, ...] = ()


class FaceDetector(Protocol):
    def detect(self, image_bgr: np.ndarray) -> list[Box]:
        """Face boxes in the image. MUST raise on failure (the pipeline then drops the frame)
        — never return an empty list to hide an error."""
        ...


class YuNetFaceDetector:
    """OpenCV YuNet. Runs on the FULL-resolution image so small, distant faces are found.

    YuNet's largest anchors do not cover a face that fills most of a full-resolution frame, so
    a second pass runs on a copy scaled to `coarse_side` (long side) and the results are merged.
    """

    def __init__(
        self,
        model_path: Path,
        score_threshold: float,
        nms_threshold: float = 0.3,
        coarse_side: int = 320,
    ) -> None:
        if not model_path.is_file():
            raise FileNotFoundError(f"YuNet model not found: {model_path}")
        self._detector = cv2.FaceDetectorYN.create(
            str(model_path), "", (320, 320), score_threshold, nms_threshold, 5000
        )
        self._coarse_side = coarse_side
        self._lock = threading.Lock()  # one cv2 detector must not run in two threads at once

    def _run(self, image_bgr: np.ndarray, scale: float) -> list[Box]:
        height, width = image_bgr.shape[:2]
        self._detector.setInputSize((width, height))
        _, found = self._detector.detect(image_bgr)
        if found is None:
            return []
        # Each row: x, y, w, h, 5 landmarks (10 values), score. The box and the score are used.
        return [
            Box(
                round(row[0] / scale),
                round(row[1] / scale),
                round(row[2] / scale),
                round(row[3] / scale),
                score=round(float(row[14]), 3),
            )
            for row in found
        ]

    def detect(self, image_bgr: np.ndarray) -> list[Box]:
        height, width = image_bgr.shape[:2]
        with self._lock:
            boxes = self._run(image_bgr, 1.0)
            scale = self._coarse_side / max(width, height)
            if scale < 0.5:  # only worth a second pass when the frame is much larger
                size = (max(1, round(width * scale)), max(1, round(height * scale)))
                small = cv2.resize(image_bgr, size, interpolation=cv2.INTER_AREA)
                for box in self._run(small, scale):
                    if all(box.iou(known) < 0.3 for known in boxes):
                        boxes.append(box)
        return [b for b in boxes if b.w > 0 and b.h > 0]


def blur_region(image_bgr: np.ndarray, box: Box, strength: float) -> bool:
    """Gaussian-blur one rectangle IN PLACE. Returns False if the box is outside the image.

    sigma = strength x the box's long side. For speed the region is shrunk until that sigma is
    about 3 px, blurred there and scaled back — the same result as one very large kernel.
    """
    height, width = image_bgr.shape[:2]
    region = box.clipped(width, height)
    if region.w < 1 or region.h < 1:
        return False
    roi = image_bgr[region.y : region.y + region.h, region.x : region.x + region.w]
    if region.w < 4 or region.h < 4:
        roi[:] = roi.reshape(-1, roi.shape[-1]).mean(axis=0)  # tiny: flatten to one colour
        return True
    sigma = max(2.0, strength * max(region.w, region.h))
    scale = min(1.0, 3.0 / sigma)
    small_size = (max(2, round(region.w * scale)), max(2, round(region.h * scale)))
    small = cv2.resize(roi, small_size, interpolation=cv2.INTER_AREA)
    small_sigma = sigma * scale
    kernel = math.ceil(small_sigma * 6) | 1  # odd, covers +-3 sigma
    small = cv2.GaussianBlur(small, (kernel, kernel), small_sigma, borderType=cv2.BORDER_REPLICATE)
    roi[:] = cv2.resize(small, (region.w, region.h), interpolation=cv2.INTER_LINEAR)
    return True


def backup_head_boxes(
    persons: Sequence[Box], faces: Sequence[Box], head_fraction: float
) -> list[Box]:
    """Head area (top `head_fraction`) of every person box that contains no detected face."""
    heads = []
    for person in persons:
        if any(person.contains(face.center) for face in faces):
            continue
        heads.append(Box(person.x, person.y, person.w, max(1, round(person.h * head_fraction))))
    return heads


def _xywh(box: Box) -> list[int]:
    return [box.x, box.y, box.w, box.h]


def describe_regions(
    faces: Sequence[Box], persons: Sequence[Box], *, padding: float, head_fraction: float
) -> list[dict]:
    """Where each blurred region comes from, in the order `blur_faces` blurs them — for the
    pipeline's events (which detector caused a blur, with its score). Same rules as
    `blur_faces`: padded face boxes, then the head area of every person box without a face."""
    items: list[dict] = [
        {
            "source": "face",
            "score": face.score,
            "face_box": _xywh(face),
            "box": _xywh(face.padded(padding)),
        }
        for face in faces
    ]
    for person in persons:
        if any(person.contains(face.center) for face in faces):
            continue
        head = Box(person.x, person.y, person.w, max(1, round(person.h * head_fraction)))
        items.append(
            {
                "source": "person_head",
                "person_confidence": person.score,
                "person_box": _xywh(person),
                "box": _xywh(head),
            }
        )
    return items


def blur_faces(
    image_bgr: np.ndarray,
    faces: Sequence[Box],
    persons: Sequence[Box],
    *,
    padding: float,
    head_fraction: float,
    strength: float,
) -> tuple[np.ndarray, int]:
    """Return (a blurred COPY of the image, number of regions blurred). The input is untouched,
    so the caller can simply drop it afterwards."""
    out = image_bgr.copy()
    regions = [face.padded(padding) for face in faces]
    regions += backup_head_boxes(persons, faces, head_fraction)
    blurred = sum(blur_region(out, region, strength) for region in regions)
    return out, blurred
