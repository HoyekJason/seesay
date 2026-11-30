import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings


def test_config_returns_thresholds_and_publish_limits(client: TestClient) -> None:
    res = client.get("/api/system/config")
    assert res.status_code == 200
    body = res.json()
    assert "strategy" not in body  # all processing is on the server: nothing to choose
    assert body["server_sample_fps"] == 1
    assert body["publish_max_frame_bytes"] == 4 * 1024 * 1024 and body["publish_max_side"] == 1920
    assert body["frame_retention_minutes"] == 30
    t = body["thresholds"]
    assert t["blur_min_laplacian_var"] == 100
    assert t["phash_min_hamming_distance"] == 10
    assert not any(name.startswith("keyframe_") for name in t)  # phone-side filter is gone


def test_config_never_exposes_secrets(client: TestClient) -> None:
    text = client.get("/api/system/config").text.lower()
    for word in ("secret", "access_key", "api_key", "database_url"):
        assert word not in text


def test_status_ok_when_all_checks_pass(client: TestClient) -> None:
    res = client.get("/api/system/status")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["checks"]["database"] == {"ok": True, "latency_ms": 1.5, "detail": None}
    assert body["vision_provider"] == "mock"
    assert body["resources"]["ram_total_mb"] > 0


def test_status_degraded_but_answers_when_storage_down(degraded_client: TestClient) -> None:
    res = degraded_client.get("/api/system/status")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "degraded"
    assert body["checks"]["storage"]["ok"] is False
    assert "ConnectionError" in body["checks"]["storage"]["detail"]


def test_status_reports_models_and_queue(client: TestClient) -> None:
    body = client.get("/api/system/status").json()
    assert "strategy" not in body
    assert body["queue_depth"] == 0
    assert body["enrichment_queue_depth"] == 0 and body["enrichment_skipped"] == 0
    # models_dir is empty here: nothing is loaded, and the backend still answers
    assert not any(body["models_loaded"].values())
    assert set(body["models_loaded"]) == {
        "yunet",
        "yolo",
        "sface",
        "easyocr",
        "clip",
        "clip_text",
        "whisper",
        "yolo_world",
    }
    assert body["gemini_daily_limit"] == 500
    # YOLO-World (0.13.0) is off by default and then not running
    assert body["world_detection_enabled"] is False and body["world_detection_running"] is False
    # Arabic OCR (0.13.1) is off by default
    assert body["arabic_ocr_enabled"] is False and body["arabic_ocr_loaded"] is False
    assert "gemini_requests_today" in body  # None here: no database in this test


def test_invalid_settings_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, server_sample_fps=0)
