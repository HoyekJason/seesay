"""Face detection and the blur itself — CLAUDE.md rule 3.

- `YuNetFaceDetector` wraps OpenCV's `cv2.FaceDetectorYN`. It answers "where are faces?" and
  keeps each face's 5 landmarks (eyes, nose, mouth corners) on the box: the keeper exception
  (processing/keeper.py, 0.10.0) needs them to align a face before comparing it with the one
  enrolled keeper. Nothing about a face is kept after the picture is processed.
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
    of equality and is dropped by `padded` / `clipped`. `landmarks` (YuNet faces only): the 5
    face landmarks as 10 values (x, y pairs) in image pixels, also not part of equality."""

    x: int
    y: int
    w: int
    h: int
    score: float | None = field(default=None, compare=False)
    landmarks: tuple[float, ...] | None = field(default=None, compare=False)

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
    # Faces (among `faces`) the live filter left unblurred as the keeper (0.10.0). The
    # pipeline decides again on its own: it does not trust this.
    keeper: tuple[Box, ...] = ()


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
        # Each row: x, y, w, h, 5 landmarks (10 values), score.
        return [
            Box(
                round(row[0] / scale),
                round(row[1] / scale),
                round(row[2] / scale),
                round(row[3] / scale),
                score=round(float(row[14]), 3),
                landmarks=tuple(round(float(v) / scale, 1) for v in row[4:14]),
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


@dataclass(frozen=True, slots=True)
class HeadRule:
    """When the person head-area backup is NOT applied.

    A hand or arm holding something up to the camera is often detected as a `person` whose box
    comes in from a side of the frame and reaches the bottom, with its top in the lower part of
    the picture; the "head area" of that box is the object held, not a head (measured Nov 20:
    15 of 16 false blurs). Such a box is skipped when it touches the left or right edge AND the
    bottom edge AND its top is below `top_below` of the frame's height. A person seated at the
    bottom of the frame (bottom edge only), or standing at a side edge (top higher up), keeps
    the backup. Faces YuNet finds are always blurred, whatever the person box."""

    enabled: bool = True
    edge_margin: float = 0.02  # within this fraction of the width / height counts as touching
    top_below: float = 0.40  # the box's top is in the lower 60 % of the frame


def is_hand_at_edge(person: Box, width: int, height: int, rule: HeadRule) -> bool:
    if not rule.enabled or width <= 0 or height <= 0:
        return False
    margin_x, margin_y = rule.edge_margin * width, rule.edge_margin * height
    side = person.x <= margin_x or person.x + person.w >= width - margin_x
    bottom = person.y + person.h >= height - margin_y
    return side and bottom and person.y > rule.top_below * height


def _head(person: Box, head_fraction: float) -> Box:
    return Box(person.x, person.y, person.w, max(1, round(person.h * head_fraction)))


def backup_head_boxes(
    persons: Sequence[Box],
    faces: Sequence[Box],
    head_fraction: float,
    *,
    size: tuple[int, int] | None = None,
    rule: HeadRule | None = None,
) -> list[Box]:
    """Head area (top `head_fraction`) of every person box that contains no detected face —
    except a box that `rule` identifies as a hand at the frame's edge (needs the image `size`,
    width x height). Without a rule every such person box gets the backup."""
    heads = []
    for person in persons:
        if any(person.contains(face.center) for face in faces):
            continue
        if rule is not None and size is not None and is_hand_at_edge(person, *size, rule):
            continue
        heads.append(_head(person, head_fraction))
    return heads


def _xywh(box: Box) -> list[int]:
    return [box.x, box.y, box.w, box.h]


def describe_regions(
    faces: Sequence[Box],
    persons: Sequence[Box],
    *,
    padding: float,
    head_fraction: float,
    size: tuple[int, int] | None = None,
    rule: HeadRule | None = None,
    keep: Sequence[Box] = (),
) -> tuple[list[dict], list[dict]]:
    """(blurred regions, skipped regions) — for the pipeline's events: which detector
    caused each blur, with its score, in the order `blur_faces` blurs them; and what was NOT
    blurred: person boxes whose head-area backup the rule skipped (hand at the frame's edge)
    and the keeper's faces (`keep`). Same rules as `blur_faces`."""
    items: list[dict] = [
        {
            "source": "face",
            "score": face.score,
            "face_box": _xywh(face),
            "box": _xywh(face.padded(padding)),
        }
        for face in faces
    ]
    skipped: list[dict] = [
        {"source": "face", "reason": "keeper", "score": face.score, "face_box": _xywh(face)}
        for face in keep
    ]
    seen = [*faces, *keep]
    for person in persons:
        if any(person.contains(face.center) for face in seen):
            continue
        if rule is not None and size is not None and is_hand_at_edge(person, *size, rule):
            skipped.append(
                {
                    "source": "person_head",
                    "reason": "hand_at_edge",
                    "person_confidence": person.score,
                    "person_box": _xywh(person),
                }
            )
            continue
        head = _head(person, head_fraction)
        items.append(
            {
                "source": "person_head",
                "person_confidence": person.score,
                "person_box": _xywh(person),
                "box": _xywh(head),
            }
        )
    return items, skipped


def blur_faces(
    image_bgr: np.ndarray,
    faces: Sequence[Box],
    persons: Sequence[Box],
    *,
    padding: float,
    head_fraction: float,
    strength: float,
    head_rule: HeadRule | None = None,
    keep: Sequence[Box] = (),
) -> tuple[np.ndarray, int]:
    """Return (a blurred COPY of the image, number of regions blurred). The input is untouched,
    so the caller can simply drop it afterwards. `head_rule` skips the head-area backup for a
    hand at the frame's edge (faces are always blurred).

    `keep`: faces recognised as the enrolled keeper (processing/keeper.py) — left unblurred.
    They still count as "a face inside this person box", so the keeper's own person box gets
    no head-area blur either. Every face in `faces` is blurred."""
    out = image_bgr.copy()
    height, width = image_bgr.shape[:2]
    regions = [face.padded(padding) for face in faces]
    regions += backup_head_boxes(
        persons, [*faces, *keep], head_fraction, size=(width, height), rule=head_rule
    )
    blurred = sum(blur_region(out, region, strength) for region in regions)
    return out, blurred
