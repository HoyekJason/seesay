"""Phone settings over WS /ws/publish and SOS alerts in memory (0.9.0). No database needed."""

import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.api.publish import get_ws_session_lookup
from app.core.config import Settings
from app.core.events import EventBus
from app.main import create_app
from app.streaming import phone_settings
from app.streaming.alerts import AlertBook

SESSION = uuid.uuid4()
TOKEN = "test-token-not-real"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PHONE = {"questionLanguage": "auto", "pictureSize": "1280x720", "quality": 0.5, "silenceMs": 1500}


def make_client(token: str) -> TestClient:
    app = create_app(Settings(_env_file=None, models_dir="models/none", api_token=token))

    async def exists(session_id: uuid.UUID) -> bool:
        return session_id == SESSION

    app.dependency_overrides[get_ws_session_lookup] = lambda: exists
    return TestClient(app)


@pytest.fixture
def client() -> Iterator[TestClient]:
    with make_client(TOKEN) as c:
        yield c


def phone(client: TestClient):
    return client.websocket_connect(f"/ws/publish?session_id={SESSION}", headers=AUTH)


def test_the_phone_reports_its_settings_and_never_its_token(client: TestClient) -> None:
    assert client.get("/api/phone/settings", headers=AUTH).json()["connected"] is False
    with phone(client) as ws:
        ws.send_json(
            {"type": "settings", "settings": {**PHONE, "token": "secret", "serverAddress": "x"}}
        )
        ws.send_json({"type": "hello", "now_ms": 0})
        ws.receive_json()  # the hello answer: the settings message was handled before it
        body = client.get("/api/phone/settings", headers=AUTH).json()
        assert body["connected"] is True and body["settings"] == PHONE
        assert body["reported_at"] is not None
    assert client.get("/api/phone/settings", headers=AUTH).json()["connected"] is False


def test_a_change_is_sent_to_the_phone_which_applies_it_and_confirms(client: TestClient) -> None:
    result: dict = {}
    with phone(client) as ws:
        ws.send_json({"type": "settings", "settings": PHONE})
        ask = threading.Thread(
            target=lambda: result.update(
                response=client.put(
                    "/api/phone/settings",
                    json={"changes": {"silenceMs": 3000, "voiceEnabled": False}},
                    headers=AUTH,
                )
            )
        )
        ask.start()
        message = ws.receive_json()
        assert message["type"] == "settings.set"
        assert message["changes"] == {"silenceMs": 3000, "voiceEnabled": False}
        applied = {**PHONE, "silenceMs": 3000, "voiceEnabled": False}
        ws.send_json({"type": "settings.applied", "id": message["id"], "settings": applied})
        ask.join(5)
    response = result["response"]
    assert response.status_code == 200, response.text
    assert response.json()["settings"] == applied


def test_the_phones_refusal_is_reported(client: TestClient) -> None:
    result: dict = {}
    with phone(client) as ws:
        ask = threading.Thread(
            target=lambda: result.update(
                response=client.put(
                    "/api/phone/settings", json={"changes": {"pictureSize": "9x9"}}, headers=AUTH
                )
            )
        )
        ask.start()
        message = ws.receive_json()
        ws.send_json(
            {"type": "settings.applied", "id": message["id"], "error": "unknown picture size"}
        )
        ask.join(5)
    assert result["response"].status_code == 422
    assert "unknown picture size" in result["response"].json()["detail"]


def test_no_phone_no_confirmation_and_bad_values_are_refused(
    client: TestClient, monkeypatch
) -> None:
    put = lambda changes: client.put("/api/phone/settings", json={"changes": changes}, headers=AUTH)  # noqa: E731
    assert put({"silenceMs": 1500}).status_code == 409  # no phone
    assert put({"silenceMs": 1234}).status_code == 422  # not a choice the app offers
    assert put({"speechRate": 5}).status_code == 422
    assert put({"token": "x"}).status_code == 422  # unknown field
    assert put({}).status_code == 422
    monkeypatch.setattr(phone_settings, "APPLY_TIMEOUT_S", 0.2)
    with phone(client):
        assert put({"silenceMs": 1500}).status_code == 504  # the phone never answers


def test_without_api_token_the_dashboard_may_change_the_phone() -> None:
    # Trusted LAN, no token configured: open like every other endpoint (no phone here: 409).
    with make_client("") as open_client:
        response = open_client.put("/api/phone/settings", json={"changes": {"silenceMs": 1500}})
        assert response.status_code == 409


def test_settings_need_the_token_when_one_is_set(client: TestClient) -> None:
    assert client.get("/api/phone/settings").status_code == 401
    assert (
        client.put("/api/phone/settings", json={"changes": {"silenceMs": 1500}}).status_code == 401
    )


def test_alerts_stay_until_seen_and_events_tell_every_dashboard() -> None:
    published: list[str] = []

    class RecordingBus(EventBus):
        def publish(self, type_: str, **data):
            published.append(type_)
            return super().publish(type_, **data)

    book = AlertBook(RecordingBus())
    now = datetime.now(UTC)
    first = book.raise_alert(None, uuid.uuid4(), now - timedelta(seconds=3), now)
    second = book.raise_alert(SESSION, None, None, now + timedelta(seconds=1))
    assert first.frame_age_s == 3.0 and second.frame_id is None
    assert [a.id for a in book.active()] == [second.id, first.id]  # newest first
    assert book.seen(first.id) is first and first.seen_at is not None
    assert [a.id for a in book.active()] == [second.id]
    assert book.seen("nope") is None
    book.seen(first.id)  # seen twice: one event only
    assert published == ["sos.raised", "sos.raised", "sos.seen"]
