"""POST /api/frames validation (no database, no storage, no model weights)."""

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import cv2
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_pipeline, get_session_lookup
from app.main import create_app
from app.processing.faces import Box
from app.workers.analysis import AnalysisQueue
from tests.processing.helpers import (
    FakeFaces,
    MemorySink,
    MemoryStorage,
    make_pipeline,
    make_settings,
    sharp_image,
    to_jpeg,
)

SESSION = uuid.uuid4()
JPEG = to_jpeg(sharp_image())


class Harness:
    def __init__(self, client: TestClient, storage: MemoryStorage, sink: MemorySink) -> None:
        self.client, self.storage, self.sink = client, storage, sink

    def post(self, data: bytes = JPEG, content_type: str = "image/jpeg", **meta):
        metadata = {
            "session_id": str(SESSION),
            "captured_at": datetime.now(UTC).isoformat(),
            **meta,
        }
        return self.client.post(
            "/api/frames",
            files={"image": ("frame.jpg", data, content_type)},
            data={"metadata": json.dumps(metadata)},
        )


def make_harness(queue: AnalysisQueue | None = None, **settings_overrides) -> Iterator[Harness]:
    settings = make_settings(**settings_overrides)
    pipeline, storage, sink, _ = make_pipeline(
        settings=settings, faces=FakeFaces([Box(500, 200, 160, 200)]), queue=queue
    )
    app = create_app(settings)

    async def exists(session_id: uuid.UUID) -> bool:
        return session_id == SESSION

    app.dependency_overrides[get_session_lookup] = lambda: exists
    app.dependency_overrides[get_pipeline] = lambda: pipeline
    with TestClient(app) as client:
        yield Harness(client, storage, sink)


@pytest.fixture
def api() -> Iterator[Harness]:
    yield from make_harness()


def test_valid_upload_is_stored_blurred(api: Harness) -> None:
    res = api.post(blur_score=412.5, phash="0f" * 8, counters={"checked": 6, "rejected_blur": 2})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["stored"] is True and body["reason"] is None
    frame = body["frame"]
    assert frame["session_id"] == str(SESSION) and frame["source"] == "phone"
    assert (frame["width"], frame["height"]) == (1280, 720)
    assert frame["faces_blurred"] == 1
    assert frame["image_url"] == f"/api/frames/{frame['id']}/image"
    assert frame["thumb_url"] == f"/api/frames/{frame['id']}/thumb"
    assert "amazonaws" not in res.text and "8333" not in res.text  # no storage URL leaks out
    assert len(api.storage.objects) == 2 and JPEG not in api.storage.objects.values()
    phone = next(e for e in api.sink.events if e.step == "phone_filter")
    assert phone.detail["counters"]["rejected_blur"] == 2 and phone.detail["blur_score"] == 412.5


def test_server_rejects_a_blurry_frame_with_200_and_a_reason(api: Harness) -> None:
    res = api.post(to_jpeg(cv2.GaussianBlur(sharp_image(), (0, 0), 12)))
    assert res.status_code == 200
    assert res.json() == {"stored": False, "reason": "blurry", "frame": None}
    assert api.storage.objects == {}


def test_unknown_session_is_404(api: Harness) -> None:
    assert api.post(session_id=str(uuid.uuid4())).status_code == 404
    assert api.storage.objects == {}


@pytest.mark.parametrize("content_type", ["image/png", "image/heic", "application/octet-stream"])
def test_only_jpeg_content_type_is_accepted(api: Harness, content_type: str) -> None:
    assert api.post(content_type=content_type).status_code == 415


def test_jpeg_content_type_with_other_bytes_is_415(api: Harness) -> None:
    png = cv2.imencode(".png", sharp_image(64, 64))[1].tobytes()
    assert api.post(png).status_code == 415
    assert api.post(b"").status_code == 415


def test_image_over_the_limit_is_413() -> None:
    for api in make_harness(frame_max_upload_bytes=len(JPEG) - 1):
        assert api.post().status_code == 413
        assert api.storage.objects == {}
    for api in make_harness(frame_max_upload_bytes=len(JPEG)):
        assert api.post().status_code == 200


def test_default_limit_is_2_mb() -> None:
    assert make_settings().frame_max_upload_bytes == 2 * 1024 * 1024


@pytest.mark.parametrize(
    "metadata",
    [
        "not json",
        json.dumps({"captured_at": "2026-11-10T10:00:00Z"}),  # no session
        json.dumps({"session_id": "nope", "captured_at": "2026-11-10T10:00:00Z"}),
        json.dumps({"session_id": str(SESSION)}),  # no captured_at
        json.dumps({"session_id": str(SESSION), "captured_at": "x"}),
        json.dumps(
            {"session_id": str(SESSION), "captured_at": "2026-11-10T10:00:00Z", "phash": "zz"}
        ),
    ],
)
def test_bad_metadata_is_422(api: Harness, metadata: str) -> None:
    res = api.client.post(
        "/api/frames",
        files={"image": ("frame.jpg", JPEG, "image/jpeg")},
        data={"metadata": metadata},
    )
    assert res.status_code == 422
    assert api.storage.objects == {}


def test_missing_parts_are_422(api: Harness) -> None:
    assert api.client.post("/api/frames", data={"metadata": "{}"}).status_code == 422
    files = {"image": ("frame.jpg", JPEG, "image/jpeg")}
    assert api.client.post("/api/frames", files=files).status_code == 422


def test_future_capture_time_is_clamped_to_now(api: Harness) -> None:
    future = datetime.now(UTC) + timedelta(hours=3)
    assert api.post(captured_at=future.isoformat()).json()["stored"] is True
    assert api.sink.frames[0].captured_at <= datetime.now(UTC)


def test_full_queue_is_503() -> None:
    for api in make_harness(queue=AnalysisQueue(1, max_pending=0)):
        res = api.post()
        assert res.status_code == 503 and res.headers["retry-after"] == "1"
        assert api.storage.objects == {}


def test_config_tells_the_phone_its_thresholds_and_the_upload_limit(api: Harness) -> None:
    config = api.client.get("/api/system/config").json()
    assert config["frame_max_upload_bytes"] == 2 * 1024 * 1024
    thresholds = config["thresholds"]
    assert thresholds["quality_resize_px"] == 640
    assert thresholds["blur_min_laplacian_var"] == 100
    assert thresholds["keyframe_check_interval_ms"] == 250
    assert thresholds["keyframe_min_interval_ms"] == 1000
    assert thresholds["keyframe_max_per_second"] == 1
    assert thresholds["phash_min_hamming_distance"] == 10


def test_status_reports_queue_depth_and_models(api: Harness) -> None:
    status = api.client.get("/api/system/status").json()
    assert status["queue_depth"] == 0
    assert status["models_loaded"] == {"yunet": False, "yolo": False}  # models_dir is empty here
