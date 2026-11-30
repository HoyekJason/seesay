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
from app.processing.keeper import FaceRecognizer, SFaceRecognizer
from app.processing.ocr import TextReader
from app.retrieval.embeddings import ImageEmbedder, TextEmbedder

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Detectors:
    faces: FaceDetector | None
    persons: ObjectDetector | None
    # Second YuNet instance at the lower re-check threshold, run on the image about to be stored.
    recheck: FaceDetector | None = None
    errors: dict[str, str] = field(default_factory=dict)
    # SFace, for the keeper exception only (0.10.0). Optional: without it everyone is blurred.
    recognizer: FaceRecognizer | None = None

    @property
    def ready(self) -> bool:
        return self.faces is not None and self.persons is not None and self.recheck is not None

    def loaded(self) -> dict[str, bool]:
        return {
            "yunet": self.faces is not None and self.recheck is not None,
            "yolo": self.persons is not None,
            "sface": self.recognizer is not None,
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
        settings.sface_model,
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

    recognizer: FaceRecognizer | None = None
    try:
        recognizer = SFaceRecognizer(weights_path(settings, settings.sface_model))
    except Exception as exc:
        # Not fatal: the keeper exception is then unavailable and every face is blurred.
        logger.warning("model sface not loaded — keeper exception unavailable: %s", exc)
        errors["sface"] = f"{type(exc).__name__}: {exc}"

    _cap_threads(settings.processing_threads)

    for name, message in errors.items():
        if name != "sface":
            logger.warning("model %s not loaded — no frame will be stored: %s", name, message)
    return Detectors(
        faces=faces, persons=persons, recheck=recheck, errors=errors, recognizer=recognizer
    )


@dataclass(frozen=True)
class Enrichers:
    """Models of the enrichment stage. Either may be missing: frames are then stored without
    text or without an embedding (they are never dropped for that)."""

    reader: TextReader | None
    embedder: ImageEmbedder | None
    errors: dict[str, str] = field(default_factory=dict)

    def loaded(self) -> dict[str, bool]:
        return {"easyocr": self.reader is not None, "clip": self.embedder is not None}


_enricher_cache: dict[tuple, Enrichers] = {}


def load_enrichers(settings: Settings) -> Enrichers:
    """Blocking (seconds). Cached per configuration. Both models honour DEVICE (cpu | cuda)."""
    ocr_dir = REPO_ROOT / settings.models_dir / settings.ocr_models_subdir
    clip_dir = REPO_ROOT / settings.models_dir / settings.clip_model
    key = (
        str(ocr_dir),
        str(clip_dir),
        tuple(settings.ocr_languages),
        settings.device,
        settings.thresholds.ocr_keep_confidence,
        settings.processing_threads,
        settings.arabic_ocr_enabled,
    )
    with _cache_lock:
        if key not in _enricher_cache:
            _enricher_cache[key] = _load_enrichers(settings, ocr_dir, clip_dir)
        return _enricher_cache[key]


def _load_enrichers(settings: Settings, ocr_dir: Path, clip_dir: Path) -> Enrichers:
    errors: dict[str, str] = {}
    reader: TextReader | None = None
    try:
        from app.processing.ocr import REQUIRED_FILES, EasyOcrReader

        # Checked before importing anything heavy, so a machine without the weights starts fast.
        missing = [name for name in REQUIRED_FILES if not (ocr_dir / name).is_file()]
        if missing:
            raise FileNotFoundError(f"EasyOCR models not found in {ocr_dir}: {missing}")
        reader = EasyOcrReader(
            ocr_dir,
            settings.ocr_languages,
            settings.device,
            settings.thresholds.ocr_keep_confidence,
            arabic=settings.arabic_ocr_enabled,
        )
        reader.read(np.zeros((64, 64, 3), np.uint8))  # warm up
    except Exception as exc:
        reader = None
        errors["easyocr"] = f"{type(exc).__name__}: {exc}"

    embedder: ImageEmbedder | None = None
    try:
        if not (clip_dir / "0_CLIPModel" / "model.safetensors").is_file():
            raise FileNotFoundError(f"CLIP weights not found in {clip_dir}")
        from app.retrieval.embeddings import ClipImageEmbedder

        embedder = ClipImageEmbedder(clip_dir, settings.device, settings.clip_model)
        warm = cv2.imencode(".jpg", np.zeros((64, 64, 3), np.uint8))[1]
        embedder.embed_jpeg(warm.tobytes())  # warm up
    except Exception as exc:
        embedder = None
        errors["clip"] = f"{type(exc).__name__}: {exc}"

    _cap_threads(settings.processing_threads)  # the imports above may reset the thread caps
    for name, message in errors.items():
        logger.warning("model %s not loaded — frames are stored without it: %s", name, message)
    return Enrichers(reader=reader, embedder=embedder, errors=errors)


def load_text_embedder(settings: Settings) -> tuple[TextEmbedder | None, str | None]:
    """Blocking (seconds). The multilingual text encoder for search; (None, error) when its
    weights are missing — search then ranks by text and time only."""
    model_dir = REPO_ROOT / settings.models_dir / settings.text_clip_model
    try:
        if not (model_dir / "model.safetensors").is_file():
            raise FileNotFoundError(f"multilingual CLIP weights not found in {model_dir}")
        from app.retrieval.embeddings import ClipTextEmbedder

        embedder = ClipTextEmbedder(model_dir, settings.device, settings.text_clip_model)
        embedder.embed_text("warm up")
    except Exception as exc:
        logger.warning("model clip_text not loaded — search uses text and time only: %s", exc)
        return None, f"{type(exc).__name__}: {exc}"
    finally:
        _cap_threads(settings.processing_threads)
    return embedder, None


def load_world_detector(settings: Settings):  # -> tuple[WorldDetector | None, str | None]
    """Blocking (seconds). YOLO-World for keyframes (0.13.0); (None, error) when it is switched
    off or its model is missing — keyframes are then stored without door / stairs labels."""
    if not settings.world_detection_enabled:
        return None, "disabled (WORLD_DETECTION_ENABLED=false)"
    try:
        if settings.world_separate_process:
            from app.processing.world_process import WorldProcess

            # one thread, in its own process; warmed up there
            return WorldProcess(
                weights_path(settings, settings.world_model),
                settings.world_min_confidence,
                settings.world_imgsz,
            ), None
        from app.processing.world import WorldDetector

        detector = WorldDetector(
            weights_path(settings, settings.world_model),
            settings.world_min_confidence,
            settings.world_imgsz,
        )
        detector.detect(np.zeros((360, 640, 3), np.uint8))  # warm up (the first call is slow)
    except Exception as exc:
        logger.warning("model yolo_world not loaded — no door / stairs labels: %s", exc)
        return None, f"{type(exc).__name__}: {exc}"
    finally:
        _cap_threads(settings.processing_threads)
    return detector, None


def load_transcriber(settings: Settings):  # -> tuple[Transcriber | None, str | None]
    """Blocking (seconds). faster-whisper for voice questions; (None, error) when the model is
    missing — voice questions then get "I can't understand audio right now" (503)."""
    model_dir = REPO_ROOT / settings.models_dir / f"faster-whisper-{settings.whisper_model}"
    try:
        from app.assistant.stt import WhisperTranscriber

        transcriber = WhisperTranscriber(
            model_dir,
            settings.whisper_model,
            settings.device,
            settings.stt_threads,
            settings.stt_beam_size,
            settings.question_max_audio_s,
            hints={"en": settings.stt_hints_en, "fr": settings.stt_hints_fr},
            arabic_dir=(
                REPO_ROOT / settings.models_dir / settings.whisper_arabic_model
                if settings.whisper_arabic_model
                else None
            ),
            arabic_name=settings.whisper_arabic_model or None,
        )
        if transcriber.arabic_error:
            logger.warning(
                "Arabic speech model not loaded — Arabic uses %s: %s",
                settings.whisper_model,
                transcriber.arabic_error,
            )
        _warm_up_transcriber(transcriber)
        if transcriber.arabic_model_name:
            _warm_up_transcriber(transcriber, "ar")
    except Exception as exc:
        logger.warning("model whisper not loaded — voice questions are refused: %s", exc)
        return None, f"{type(exc).__name__}: {exc}"
    finally:
        _cap_threads(settings.processing_threads)
    return transcriber, None


def _warm_up_transcriber(transcriber, language: str = "en") -> None:
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16_000)
        out.writeframes(bytes(2 * 16_000))  # one second of silence (16-bit zeros)
    transcriber.transcribe(buffer.getvalue(), language)
