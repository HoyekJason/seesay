"""Shared access token: required on every HTTP and WebSocket request when API_TOKEN is set."""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.publish import get_ws_session_lookup
from app.core.config import Settings
from app.main import create_app

TOKEN = "test-token-not-a-real-secret"


def make_client(token: str) -> TestClient:
    app = create_app(Settings(_env_file=None, models_dir="models/none", api_token=token))

    async def exists(_: uuid.UUID) -> bool:
        return True

    app.dependency_overrides[get_ws_session_lookup] = lambda: exists
    return TestClient(app)


@pytest.fixture
def locked() -> Iterator[TestClient]:
    with make_client(TOKEN) as client:
        yield client


@pytest.fixture
def unlocked() -> Iterator[TestClient]:
    with make_client("") as client:
        yield client


def test_without_a_configured_token_everything_is_open(unlocked: TestClient) -> None:
    assert unlocked.get("/api/system/config").status_code == 200
    assert unlocked.get("/api/auth/check").json() == {"required": False, "authorized": True}
    with unlocked.websocket_connect("/ws/events") as ws:
        assert ws.receive_json()["type"] == "stream.state"


@pytest.mark.parametrize(
    "path",
    ["/api/system/status", "/api/system/config", "/api/stream/state", "/docs", "/openapi.json"],
)
def test_http_requests_need_the_token(locked: TestClient, path: str) -> None:
    res = locked.get(path)
    assert res.status_code == 401 and res.headers["www-authenticate"] == "Bearer"
    assert locked.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert locked.get(path, headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_post_requests_need_the_token_too(locked: TestClient) -> None:
    body = {"sdp": "v=0", "type": "offer"}
    assert locked.post("/api/stream/watch", json=body).status_code == 401
    ok = locked.post("/api/stream/watch", json=body, headers={"Authorization": f"Bearer {TOKEN}"})
    assert ok.status_code == 400  # reached the handler (the SDP is invalid on purpose)


def test_check_is_open_and_reports_the_state(locked: TestClient) -> None:
    assert locked.get("/api/auth/check").json() == {"required": True, "authorized": False}
    authorized = locked.get("/api/auth/check", headers={"Authorization": f"Bearer {TOKEN}"})
    assert authorized.json() == {"required": True, "authorized": True}


def test_login_sets_an_httponly_cookie_that_then_authorizes(locked: TestClient) -> None:
    assert locked.post("/api/auth/login", json={"token": "wrong"}).status_code == 401
    assert locked.get("/api/system/config").status_code == 401

    res = locked.post("/api/auth/login", json={"token": TOKEN})
    assert res.status_code == 204
    cookie = res.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert locked.get("/api/system/config").status_code == 200  # the client keeps the cookie
    with locked.websocket_connect("/ws/events") as ws:  # ... and sends it on WebSockets
        assert ws.receive_json()["type"] == "stream.state"

    assert locked.post("/api/auth/logout").status_code == 204
    assert locked.get("/api/system/config").status_code == 401


@pytest.mark.parametrize("path", ["/ws/events", f"/ws/publish?session_id={uuid.uuid4()}"])
def test_websockets_need_the_token(locked: TestClient, path: str) -> None:
    with pytest.raises(WebSocketDisconnect) as refused, locked.websocket_connect(path):
        pass
    assert refused.value.code == 4401
    with locked.websocket_connect(path, headers={"Authorization": f"Bearer {TOKEN}"}) as ws:
        if path.startswith("/ws/events"):
            assert ws.receive_json()["type"] == "stream.state"


def test_the_token_never_appears_in_a_response(locked: TestClient) -> None:
    headers = {"Authorization": f"Bearer {TOKEN}"}
    for path in ("/api/system/config", "/api/system/status", "/api/auth/check"):
        assert TOKEN not in locked.get(path, headers=headers).text
