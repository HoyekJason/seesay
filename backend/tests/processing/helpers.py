"""In-memory doubles for the pipeline tests: no Docker, no model weights, no network."""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime

import cv2
import numpy as np

from app.core.config import Settings
from app.core.events import EventBus
from app.database.repositories.frames import NewEvent, NewFrame
from app.processing.detect import Detection
from app.processing.faces import Box
from app.processing.loader import Detectors
from app.processing.pipeline import FrameInput, FramePipeline
from app.workers.analysis import AnalysisQueue


class MemoryStorage:
    bucket = "test"

    def __init__(self, log: list[str] | None = None) -> None:
        self.objects: dict[str, bytes] = {}
        self.log = log if log is not None else []

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        assert content_type == "image/jpeg"
        self.log.append("put")
        self.objects[key] = data

    def delete_keys(self, keys: list[str]) -> None:
        for key in keys:
            self.objects.pop(key, None)


class MemorySink:
    def __init__(self, fail: bool = False) -> None:
        self.frames: list[NewFrame] = []
        self.events: list[NewEvent] = []
        self.objects: dict = {}
        self.enrichments: list[dict] = []
        self.fail = fail

    async def save(self, frame: NewFrame | None, events: list[NewEvent], objects=()) -> None:
        if self.fail:
            raise ConnectionError("database down")
        if frame is not None:
            self.frames.append(frame)
            self.objects[frame.id] = list(objects)
        self.events.extend(events)

    async def save_enrichment(
        self, frame_id, *, texts, embedding, embedding_model, informative, events
    ) -> bool:
        if self.fail:
            raise ConnectionError("database down")
        self.enrichments.append(
            {
                "frame_id": frame_id,
                "texts": list(texts),
                "embedding": embedding,
                "embedding_model": embedding_model,
                "informative": informative,
            }
        )
        self.events.extend(events)
        return True


class FakeFaces:
    def __init__(self, boxes: list[Box], log: list[str] | None = None, fail: bool = False):
        self.boxes, self.log, self.fail = boxes, log if log is not None else [], fail

    def detect(self, image_bgr: np.ndarray) -> list[Box]:
        self.log.append("faces")
        if self.fail:
            raise RuntimeError("face detector exploded")
        return list(self.boxes)


class FakeRecheck:
    """Re-check detector double: returns the next list of boxes on every call, then nothing."""

    def __init__(self, rounds: list[list[Box]] | None = None, fail: bool = False) -> None:
        self.rounds, self.calls, self.fail = list(rounds or []), 0, fail

    def detect(self, image_bgr: np.ndarray) -> list[Box]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("re-check detector exploded")
        return self.rounds.pop(0) if self.rounds else []


class FakePersons:
    def __init__(self, boxes: list[Box], log: list[str] | None = None, fail: bool = False):
        self.boxes, self.log, self.fail = boxes, log if log is not None else [], fail

    def detect(
        self, image_bgr: np.ndarray, labels: Collection[str] | None = None
    ) -> list[Detection]:
        self.log.append("persons")
        if self.fail:
            raise RuntimeError("person detector exploded")
        return [Detection("person", 0.9, box) for box in self.boxes]


def make_settings(**overrides) -> Settings:
    return Settings(_env_file=None, models_dir="models/none", **overrides)


def make_pipeline(
    *,
    faces: FakeFaces | None = None,
    persons: FakePersons | None = None,
    recheck: FakeRecheck | None = None,
    detectors: Detectors | None = None,
    storage: MemoryStorage | None = None,
    sink: MemorySink | None = None,
    settings: Settings | None = None,
    queue: AnalysisQueue | None = None,
    enricher=None,
    keeper=None,
) -> tuple[FramePipeline, MemoryStorage, MemorySink, EventBus]:
    storage = storage or MemoryStorage()
    sink = sink or MemorySink()
    bus = EventBus()
    if detectors is None:
        detectors = Detectors(
            faces=faces or FakeFaces([]),
            persons=persons or FakePersons([]),
            recheck=recheck or FakeRecheck(),
        )
    pipeline = FramePipeline(
        settings or make_settings(),
        detectors,
        storage,
        sink,
        bus,
        queue or AnalysisQueue(1, 8),
        enricher,
        keeper,
    )
    return pipeline, storage, sink, bus


def sharp_image(width: int = 1280, height: int = 720, seed: int = 1) -> np.ndarray:
    """A sharp, mid-bright BGR test pattern (random 16 px blocks): passes the quality check."""
    rng = np.random.default_rng(seed)
    blocks = rng.integers(40, 216, (height // 16 + 1, width // 16 + 1, 3), dtype=np.uint8)
    return cv2.resize(blocks, None, fx=16, fy=16, interpolation=cv2.INTER_NEAREST)[
        :height, :width
    ].copy()


def to_jpeg(image_bgr: np.ndarray, quality: int = 90) -> bytes:
    ok, data = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    return data.tobytes()


def from_jpeg(data: bytes) -> np.ndarray:
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert image is not None
    return image


def frame_input(image_bgr: np.ndarray | None = None, **overrides) -> FrameInput:
    fields = {
        "session_id": uuid.uuid4(),
        "captured_at": datetime.now(UTC),
        "jpeg": to_jpeg(sharp_image() if image_bgr is None else image_bgr),
    }
    fields.update(overrides)
    return FrameInput(**fields)
