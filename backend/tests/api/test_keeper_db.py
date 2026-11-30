"""Keeper exception end to end (0.10.0) against the real PostgreSQL and SeaweedFS, with the real
models: enrol (consent, 3 photos) -> only 3 embeddings stored -> switch on -> frames stored
through the real pipeline (the keeper, and synthetic strangers) -> still only the keeper's 3
embeddings, and no other face-sized vector anywhere -> delete -> embeddings and the frames that
showed the keeper are gone.

Skipped when the database, the storage, the model weights or the photos are missing — and when
a keeper is already enrolled (this test never touches a real enrolment).
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.processing.pipeline import FrameInput
from tests.api.test_frames_db import _storage, db_settings  # noqa: F401 — fixture
from tests.api.test_sessions import _query, _run
from tests.processing.helpers import to_jpeg
from tests.processing.test_faces import FACES_DIR, _read

ENROL = [
    "WIN_20261111_10_02_32_Pro.jpg",
    "WIN_20261111_10_02_39_Pro.jpg",
    "WIN_20261111_10_02_48_Pro.jpg",
]
KEEPER_PHOTO = "WIN_20261111_10_03_01_Pro.jpg"
STRANGERS = sorted((FACES_DIR.parent / "strangers").glob("*.jpg"))


@pytest.fixture
def client(db_settings: Settings) -> Iterator[TestClient]:  # noqa: F811
    if not all((FACES_DIR / n).is_file() for n in [*ENROL, KEEPER_PHOTO]) or not STRANGERS:
        pytest.skip("keeper photos or synthetic faces missing")
    app = create_app(db_settings)
    with TestClient(app) as c:
        if not app.state.detectors.ready or app.state.detectors.recognizer is None:
            pytest.skip(f"model weights not available: {app.state.detectors.errors}")
        if c.get("/api/keeper").json()["enrolled"]:
            pytest.skip("a keeper is already enrolled: this test does not touch it")
        session = c.post("/api/sessions", json={"label": "pytest-keeper"}).json()
        c.session_id = session["id"]  # type: ignore[attr-defined]
        try:
            yield c
        finally:
            c.delete("/api/keeper")  # never leave the test keeper behind
    url = db_settings.database_url
    keys = _run(
        _query(
            url,
            "SELECT object_key, thumb_key FROM frames WHERE session_id = CAST(:s AS uuid)",
            s=session["id"],
        )
    )
    _storage(db_settings).delete_keys([k for row in keys for k in row.values()])
    _run(
        _query(
            url, "DELETE FROM sessions WHERE device_id = CAST(:d AS uuid)", d=session["device_id"]
        )
    )
    _run(_query(url, "DELETE FROM devices WHERE id = CAST(:d AS uuid)", d=session["device_id"]))


def _photo(name: str) -> tuple[str, bytes, str]:
    return (name, to_jpeg(_read(FACES_DIR / name), 92), "image/jpeg")


def _store(client: TestClient, image: np.ndarray):
    lenient = client.app.state.pipeline  # the app's own pipeline: real detectors and the gate
    return client.portal.call(
        lenient.ingest,
        FrameInput(
            session_id=uuid.UUID(client.session_id),  # type: ignore[attr-defined]
            captured_at=datetime.now(UTC),
            jpeg=to_jpeg(image, 95),
        ),
    )


def _count(settings: Settings, sql: str) -> int:
    return int(_run(_query(settings.database_url, sql))[0]["n"])


def test_enrol_switch_store_and_delete(client: TestClient, db_settings: Settings) -> None:  # noqa: F811
    # refusals
    res = client.post(
        "/api/keeper", data={"name": "Jason"}, files=[("photos", _photo(n)) for n in ENROL]
    )
    assert res.status_code == 422 and res.json()["detail"]["code"] == "consent_required"
    res = client.post(
        "/api/keeper",
        data={"name": "Jason", "consent": "true"},
        files=[("photos", _photo(n)) for n in ENROL[:2]],
    )
    assert res.json()["detail"]["code"] == "photo_count"

    # enrol: off by default, only the name and 3 embeddings
    res = client.post(
        "/api/keeper",
        data={"name": "Jason", "consent": "true"},
        files=[("photos", _photo(n)) for n in ENROL],
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["enrolled"] and body["photos"] == 3 and body["exception_enabled"] is False
    assert "embedding" not in res.text
    assert _count(db_settings, "SELECT count(*) AS n FROM keeper_embeddings") == 3
    assert client.post("/api/keeper", data={"name": "X", "consent": "true"}).status_code in (
        409,
        422,
    )

    # switched on: the keeper's frame keeps the face; strangers do not add any embedding
    assert client.put("/api/keeper/exception", json={"enabled": True}).json()["exception_enabled"]
    keeper_result = _store(client, _read(FACES_DIR / KEEPER_PHOTO))
    assert keeper_result.stored and keeper_result.frame.keeper_visible, keeper_result.reason
    for path in STRANGERS:
        canvas = np.full((720, 1280, 3), 128, np.uint8)
        face = cv2.resize(cv2.imread(str(path)), (360, 360), interpolation=cv2.INTER_AREA)
        canvas[180:540, 460:820] = face
        _store(client, canvas)
    assert _count(db_settings, "SELECT count(*) AS n FROM keeper_embeddings") == 3
    # No other column anywhere has the size of a face embedding (vector(128)).
    columns = _run(
        _query(
            db_settings.database_url,
            "SELECT c.relname AS t, a.attname AS c FROM pg_attribute a "
            "JOIN pg_class c ON c.oid = a.attrelid JOIN pg_type ty ON ty.oid = a.atttypid "
            "WHERE ty.typname = 'vector' AND a.atttypmod = 128 AND c.relkind = 'r'",
        )
    )
    assert [(r["t"], r["c"]) for r in columns] == [("keeper_embeddings", "embedding")]

    # delete: the keeper, every embedding and the frame that showed the keeper
    frame_id = str(keeper_result.frame.id)
    res = client.delete("/api/keeper")
    assert res.status_code == 200 and res.json()["frames_deleted"] >= 1
    assert _count(db_settings, "SELECT count(*) AS n FROM keeper_embeddings") == 0
    assert _count(db_settings, "SELECT count(*) AS n FROM keepers") == 0
    assert client.get(f"/api/frames/{frame_id}").status_code == 404
    assert client.get("/api/keeper").json()["enrolled"] is False
