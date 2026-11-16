"""WS /ws/publish: the phone's still pictures become the live stream (no database needed)."""

import io
import struct
import time
import uuid
from collections.abc import Iterator

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from starlette.websockets import WebSocketDisconnect

from app.api.publish import get_ws_session_lookup
from app.core.config import Settings
from app.main import create_app
from app.streaming.stills import StillDecodeError, decode_still
from tests.processing.helpers import sharp_image, to_jpeg

SESSION = uuid.uuid4()


def packet(jpeg: bytes, captured_ms: int | None = None) -> bytes:
    return struct.pack(">Q", captured_ms if captured_ms is not None else now_ms()) + jpeg


def now_ms() -> int:
    return int(time.time() * 1000)


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        models_dir="models/none",
        publish_max_frame_bytes=300_000,
        publish_max_side=1280,
    )
    app = create_app(settings)

    async def exists(session_id: uuid.UUID) -> bool:
        return session_id == SESSION

    app.dependency_overrides[get_ws_session_lookup] = lambda: exists
    with TestClient(app) as c:
        yield c


def wait_for(condition, limit_s: float = 5.0) -> None:
    deadline = time.monotonic() + limit_s
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def test_pictures_become_the_live_stream(client: TestClient) -> None:
    streams = client.app.state.streams
    jpeg = to_jpeg(sharp_image(1280, 720))
    with client.websocket_connect(f"/ws/publish?session_id={SESSION}") as ws:
        ws.send_json({"type": "hello", "now_ms": now_ms()})
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["max_frame_bytes"] == 300_000
        assert abs(hello["offset_ms"]) < 2000  # same machine: clocks agree

        for seq in (1, 2, 3):
            ws.send_bytes(packet(jpeg, now_ms() - 40))
            ack = ws.receive_json()
            assert ack["type"] == "ack" and ack["seq"] == seq
            assert (ack["bytes"], ack["width"], ack["height"]) == (len(jpeg), 1280, 720)

        wait_for(lambda: streams.latest_frame() is not None)
        latest = streams.latest_frame()
        assert (latest.frame.width, latest.frame.height) == (1280, 720)
        # capture time from the phone: slightly before the frame arrived, and a sane age
        assert latest.captured_at is not None and latest.captured_at <= latest.received_at
        assert 0.0 <= latest.age_s() < 2.0

        snapshot = streams.snapshot()
        assert snapshot["live"] and snapshot["transport"] == "websocket"
        assert snapshot["session_id"] == str(SESSION)
        assert snapshot["publisher_state"] == "connected"
        assert snapshot["jpeg_bytes"] == len(jpeg) and snapshot["stalled"] is False
        assert snapshot["last_frame_age_s"] is not None

    wait_for(lambda: not streams.snapshot()["live"])  # closing the socket ends the publisher


def test_bad_frames_are_refused_and_the_stream_goes_on(client: TestClient) -> None:
    streams = client.app.state.streams
    with client.websocket_connect(f"/ws/publish?session_id={SESSION}") as ws:
        ws.send_bytes(packet(b"\x00" * 400_000))
        assert ws.receive_json() == {"type": "error", "seq": 1, "reason": "too_large"}
        ws.send_bytes(packet(cv2.imencode(".png", sharp_image(64, 64))[1].tobytes()))
        assert ws.receive_json() == {"type": "error", "seq": 2, "reason": "not_jpeg"}
        ws.send_bytes(packet(b"\xff\xd8\xff broken"))
        assert ws.receive_json() == {"type": "error", "seq": 3, "reason": "not_jpeg"}
        ws.send_bytes(b"\x01\x02")
        assert ws.receive_json() == {"type": "error", "seq": 4, "reason": "bad_frame"}
        assert streams.latest_frame() is None

        ws.send_bytes(packet(to_jpeg(sharp_image(640, 360))))
        assert ws.receive_json()["type"] == "ack"
        wait_for(lambda: streams.latest_frame() is not None)


def test_large_pictures_are_scaled_down_and_dimensions_are_even(client: TestClient) -> None:
    with client.websocket_connect(f"/ws/publish?session_id={SESSION}") as ws:
        ws.send_bytes(packet(to_jpeg(sharp_image(1921, 1081), quality=60)))
        ack = ws.receive_json()
        assert ack["type"] == "ack" and (ack["width"], ack["height"]) == (1280, 720)


def test_unknown_or_malformed_session_is_refused(client: TestClient) -> None:
    for query, code in (
        (f"session_id={uuid.uuid4()}", 4404),
        ("session_id=nope", 4400),
        ("", 4400),
    ):
        with client.websocket_connect(f"/ws/publish?{query}") as ws:
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == code
    assert not client.app.state.streams.snapshot()["live"]


def test_reconnecting_with_the_same_session_takes_over(client: TestClient) -> None:
    streams = client.app.state.streams
    jpeg = to_jpeg(sharp_image(640, 360))
    with client.websocket_connect(f"/ws/publish?session_id={SESSION}") as first:
        first.send_bytes(packet(jpeg))
        assert first.receive_json()["type"] == "ack"
        with client.websocket_connect(f"/ws/publish?session_id={SESSION}") as second:
            second.send_bytes(packet(jpeg))
            assert second.receive_json()["type"] == "ack"
            assert streams.snapshot()["session_id"] == str(SESSION)
            # the first connection is told it was replaced
            with pytest.raises(WebSocketDisconnect) as closed:
                first.send_bytes(packet(jpeg))
                first.receive_json()
            assert closed.value.code == 4409
            assert streams.snapshot()["live"]  # the second one is still the publisher


def test_events_report_the_publisher(client: TestClient) -> None:
    with client.websocket_connect("/ws/events") as events:
        assert events.receive_json()["type"] == "stream.state"
        with client.websocket_connect(f"/ws/publish?session_id={SESSION}"):
            offered = events.receive_json()
            assert offered["type"] == "publisher.offered" and offered["transport"] == "websocket"
            assert events.receive_json()["type"] == "publisher.connected"
        types = set()
        while "publisher.disconnected" not in types:
            types.add(events.receive_json()["type"])


# ------------------------------------------------------------------ decoding


def test_decode_applies_the_exif_orientation() -> None:
    """Phones store portrait pictures as landscape pixels plus an orientation tag."""
    landscape = Image.fromarray(cv2.cvtColor(sharp_image(640, 360), cv2.COLOR_BGR2RGB))
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees clockwise to display
    buffer = io.BytesIO()
    landscape.save(buffer, format="JPEG", exif=exif)

    frame = decode_still(buffer.getvalue(), max_side=1920)
    assert (frame.width, frame.height) == (360, 640)
    assert frame.format.name == "bgr24"


def test_decode_rejects_other_data() -> None:
    with pytest.raises(StillDecodeError):
        decode_still(b"GIF89a....", 1920)
    with pytest.raises(StillDecodeError):
        decode_still(b"\xff\xd8\xff" + bytes(100), 1920)


def test_decode_keeps_the_picture_content() -> None:
    image = sharp_image(640, 360)
    frame = decode_still(to_jpeg(image, 95), 1920)
    assert np.abs(frame.to_ndarray().astype(int) - image.astype(int)).mean() < 6
