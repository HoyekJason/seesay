"""Load the detection models once (called from the FastAPI lifespan, in a thread).

If a model cannot be loaded (weights not downloaded, package missing) the backend still starts:
the live stream works, and the pipeline refuses to store any frame until both detectors are
available — a frame is never stored without the face blur (rule 3).
"""

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from app.core.config import REPO_ROOT, Settings
from app.processing.detect import ObjectDetector
from app.processing.faces import FaceDetector, YuNetFaceDetector

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Detectors:
    faces: FaceDetector | None
    persons: ObjectDetector | None
    # Second YuNet instance at the lower re-check threshold, run on the image about to be stored.
    recheck: FaceDetector | None = None
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        return self.faces is not None and self.persons is not None and self.recheck is not None

    def loaded(self) -> dict[str, bool]:
        return {
            "yunet": self.faces is not None and self.recheck is not None,
            "yolo": self.persons is not None,
        }


_cache: dict[tuple, Detectors] = {}
_cache_lock = threading.Lock()


def weights_path(settings: Settings, name: str) -> Path:
    path = Path(name)
    return path if path.is_absolute() else REPO_ROOT / settings.models_dir / name


def load_detectors(settings: Settings) -> Detectors:
    """Blocking (seconds). Cached per configuration, so several app instances in one process
    (tests) share the loaded models."""
    yunet = weights_path(settings, settings.yunet_model)
    yolo = weights_path(settings, settings.yolo_model)
    key = (
        str(yunet),
        str(yolo),
        settings.device,
        settings.face_score_threshold,
        settings.face_recheck_threshold,
        settings.person_confidence,
        settings.processing_threads,
    )
    with _cache_lock:
        if key not in _cache:
            _cache[key] = _load(settings, yunet, yolo)
        return _cache[key]


def _cap_threads(threads: int) -> None:
    """Cap OpenCV and torch intra-op threads so inference cannot take every core away from the
    live stream. Must run AFTER `ultralytics` is imported: importing it resets both (torch to
    cpu_count - 1, OpenCV to single-threaded)."""
    cv2.setNumThreads(threads)
    try:
        import torch
    except ImportError:  # no torch: the YOLO detector is unavailable anyway
        return
    torch.set_num_threads(threads)


def _load(settings: Settings, yunet: Path, yolo: Path) -> Detectors:
    errors: dict[str, str] = {}
    warmup = np.zeros((360, 640, 3), np.uint8)

    faces: FaceDetector | None = None
    recheck: FaceDetector | None = None
    try:
        faces = YuNetFaceDetector(yunet, settings.face_score_threshold)
        faces.detect(warmup)
        recheck = YuNetFaceDetector(yunet, settings.face_recheck_threshold)
        recheck.detect(warmup)
    except Exception as exc:
        faces = recheck = None
        errors["yunet"] = f"{type(exc).__name__}: {exc}"

    persons: ObjectDetector | None = None
    try:
        from app.processing.detect import YoloDetector

        persons = YoloDetector(yolo, settings.device, settings.person_confidence)
        persons.detect(warmup, labels=["person"])  # first call is slow: pay for it at startup
    except Exception as exc:
        persons = None
        errors["yolo"] = f"{type(exc).__name__}: {exc}"

    _cap_threads(settings.processing_threads)

    for name, message in errors.items():
        logger.warning("model %s not loaded — no frame will be stored: %s", name, message)
    return Detectors(faces=faces, persons=persons, recheck=recheck, errors=errors)
