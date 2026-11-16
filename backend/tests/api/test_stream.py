"""Viewer signaling over HTTP and the events WebSocket (no database needed)."""

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def make_client(session_known: bool = True) -> TestClient:
    return TestClient(create_app(Settings(_env_file=None)))


def test_the_phone_cannot_publish_over_webrtc_any_more() -> None:
    with make_client() as client:
        res = client.post("/api/stream/offer", json={"sdp": "v=0", "type": "offer"})
    assert res.status_code in (404, 405)


def test_frames_cannot_be_uploaded() -> None:
    with make_client() as client:
        res = client.post("/api/frames", files={"image": ("f.jpg", b"x", "image/jpeg")})
    assert res.status_code == 405


def test_watch_with_invalid_sdp_is_400() -> None:
    with make_client(session_known=True) as client:
        res = client.post("/api/stream/watch", json={"sdp": "not sdp", "type": "offer"})
    assert res.status_code == 400


def test_answer_type_is_rejected() -> None:
    with make_client(session_known=True) as client:
        res = client.post("/api/stream/watch", json={"sdp": "v=0", "type": "answer"})
    assert res.status_code == 422


def test_events_socket_sends_state_snapshot_first() -> None:
    with make_client(session_known=True) as client, client.websocket_connect("/ws/events") as ws:
        first = ws.receive_json()
    assert first["type"] == "stream.state"
    assert first["live"] is False
    assert first["viewers"] == 0


def test_config_exposes_ice_servers() -> None:
    with make_client(session_known=True) as client:
        assert client.get("/api/system/config").json()["ice_servers"] == []
