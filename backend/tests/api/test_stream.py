"""Signaling endpoints over HTTP and the events WebSocket (no database needed)."""

import uuid

from fastapi.testclient import TestClient

from app.api.deps import get_session_lookup
from app.core.config import Settings
from app.main import create_app


def make_client(session_known: bool) -> TestClient:
    app = create_app(Settings(_env_file=None))

    async def exists(_: uuid.UUID) -> bool:
        return session_known

    app.dependency_overrides[get_session_lookup] = lambda: exists
    return TestClient(app)


def test_offer_for_unknown_session_is_404() -> None:
    with make_client(session_known=False) as client:
        res = client.post(
            "/api/stream/offer",
            json={"session_id": str(uuid.uuid4()), "sdp": "v=0", "type": "offer"},
        )
    assert res.status_code == 404


def test_offer_with_invalid_sdp_is_400() -> None:
    with make_client(session_known=True) as client:
        res = client.post(
            "/api/stream/offer",
            json={"session_id": str(uuid.uuid4()), "sdp": "not sdp", "type": "offer"},
        )
    assert res.status_code == 400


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
