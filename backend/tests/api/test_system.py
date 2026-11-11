import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings


def test_config_returns_strategy_and_thresholds(client: TestClient) -> None:
    res = client.get("/api/system/config")
    assert res.status_code == 200
    body = res.json()
    assert body["strategy"] == "hybrid"
    assert body["frame_retention_minutes"] == 30
    t = body["thresholds"]
    assert t["blur_min_laplacian_var"] == 100
    assert t["phash_min_hamming_distance"] == 10
    assert t["keyframe_min_interval_ms"] == 1000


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


def test_invalid_strategy_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, strategy="cloud_only")
