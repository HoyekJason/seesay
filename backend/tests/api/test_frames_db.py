"""Keyframes end to end against the real PostgreSQL and SeaweedFS (docker compose):
store (through the pipeline) -> list / detail -> image streamed through the backend ->
expiry -> retention.

Skipped automatically when the database or the storage is not reachable. Fake detectors are
used so the test does not depend on model weights; everything created here is removed again.
"""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.database.repositories.frames import DbFrameSink
from app.database.session import create_engine, create_session_factory
from app.main import create_app
from app.processing.faces import Box, Detection
from app.processing.loader import Detectors
from app.processing.ocr import TextBox
from app.processing.pipeline import FrameInput, FramePipeline
from app.storage.s3 import ObjectNotFoundError, S3Storage
from app.workers.retention import run_retention_once
from tests.api.test_sessions import _db_reachable, _query, _run
from tests.processing.helpers import (
    FakeFaces,
    FakePersons,
    FakeRecheck,
    from_jpeg,
    sharp_image,
    to_jpeg,
)


def _storage(settings: Settings) -> S3Storage:
    return S3Storage(
        endpoint=settings.s3_endpoint,
        access_key=settings.s3_access_key.get_secret_value(),
        secret_key=settings.s3_secret_key.get_secret_value(),
        bucket=settings.s3_bucket,
    )


@pytest.fixture(scope="module")
def db_settings() -> Settings:
    settings = Settings()  # real .env
    if not _run(_db_reachable(settings.database_url)):
        pytest.skip("PostgreSQL not reachable or not migrated (docker compose up + alembic)")
    rows = _run(_query(settings.database_url, "SELECT to_regclass('public.frame_embeddings') AS t"))
    if rows[0]["t"] is None:
        pytest.skip("migrations not applied (alembic upgrade head)")
    try:
        _run(_storage(settings).ping())
    except Exception:
        pytest.skip("SeaweedFS not reachable (docker compose up)")
    return settings


@pytest.fixture
def client(db_settings: Settings) -> Iterator[TestClient]:
    app = create_app(db_settings)
    with TestClient(app) as c:
        state = app.state
        detectors = Detectors(
            faces=FakeFaces([Box(500, 200, 160, 200)]),
            persons=FakePersons([]),
            recheck=FakeRecheck(),
        )
        pipeline = FramePipeline(
            db_settings,
            detectors,
            state.storage,
            DbFrameSink(state.session_factory),
            state.bus,
            state.analysis,
        )
        c.pipeline = pipeline  # type: ignore[attr-defined]
        session = c.post("/api/sessions", json={"label": "pytest-frames"}).json()
        c.session_id = session["id"]  # type: ignore[attr-defined]
        yield c
    url = db_settings.database_url
    keys = _run(
        _query(
            url,
            "SELECT object_key, thumb_key FROM frames WHERE session_id = CAST(:s AS uuid)",
            s=session["id"],
        )
    )
    _storage(db_settings).delete_keys([k for row in keys for k in row.values()])
    # sessions cascade to frames and pipeline_events
    _run(
        _query(
            url, "DELETE FROM sessions WHERE device_id = CAST(:d AS uuid)", d=session["device_id"]
        )
    )
    _run(_query(url, "DELETE FROM devices WHERE id = CAST(:d AS uuid)", d=session["device_id"]))


def _upload(client: TestClient, seed: int = 1, captured_at: datetime | None = None) -> dict:
    """Store one frame the way the server does (FramePipeline.ingest, on the app's own event
    loop) and return it as the API reports it."""
    result = client.portal.call(
        client.pipeline.ingest,  # type: ignore[attr-defined]
        FrameInput(
            session_id=uuid.UUID(client.session_id),  # type: ignore[attr-defined]
            captured_at=captured_at or datetime.now(UTC),
            jpeg=to_jpeg(sharp_image(seed=seed)),
        ),
    )
    assert result.stored, result.reason
    res = client.get(f"/api/frames/{result.frame.id}")
    assert res.status_code == 200, res.text
    return res.json()


def _retention(settings: Settings, now: datetime | None = None) -> int:
    async def run() -> int:
        engine = create_engine(settings.database_url)
        try:
            return await run_retention_once(
                create_session_factory(engine), _storage(settings), now=now
            )
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_upload_list_detail_and_streamed_images(client: TestClient, db_settings: Settings) -> None:
    older = _upload(client, seed=1, captured_at=datetime.now(UTC) - timedelta(seconds=30))
    newer = _upload(client, seed=2)
    session_id = client.session_id  # type: ignore[attr-defined]

    listing = client.get("/api/frames", params={"session_id": session_id}).json()
    assert listing["total"] == 2
    assert [f["id"] for f in listing["items"]] == [newer["id"], older["id"]]  # newest first

    page = client.get("/api/frames", params={"session_id": session_id, "limit": 1, "offset": 1})
    assert [f["id"] for f in page.json()["items"]] == [older["id"]]
    cutoff = (datetime.now(UTC) - timedelta(seconds=10)).isoformat()
    recent = client.get("/api/frames", params={"session_id": session_id, "from": cutoff}).json()
    assert [f["id"] for f in recent["items"]] == [newer["id"]]
    before = client.get("/api/frames", params={"session_id": session_id, "to": cutoff}).json()
    assert [f["id"] for f in before["items"]] == [older["id"]]

    detail = client.get(f"/api/frames/{newer['id']}")
    assert detail.status_code == 200 and detail.json() == newer

    image = client.get(newer["image_url"])
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/jpeg"
    assert image.headers["cache-control"] == "no-store"
    assert int(image.headers["content-length"]) == len(image.content) == newer["size_bytes"]
    assert from_jpeg(image.content).shape[:2] == (720, 1280)
    thumb = client.get(newer["thumb_url"])
    assert thumb.status_code == 200 and max(from_jpeg(thumb.content).shape[:2]) == 320

    rows = _run(
        _query(
            db_settings.database_url,
            "SELECT status, source, (expires_at - received_at) AS ttl, object_key FROM frames "
            "WHERE id = CAST(:f AS uuid)",
            f=newer["id"],
        )
    )
    assert rows[0]["status"] == "active" and rows[0]["source"] == "server"
    minutes = rows[0]["ttl"].total_seconds() / 60
    assert abs(minutes - db_settings.frame_retention_minutes) < 0.2
    assert rows[0]["object_key"] == f"frames/{session_id}/{newer['id']}.jpg"

    steps = _run(
        _query(
            db_settings.database_url,
            "SELECT step FROM pipeline_events WHERE frame_id = CAST(:f AS uuid) ORDER BY id",
            f=newer["id"],
        )
    )
    assert [r["step"] for r in steps] == [
        "decode",
        "quality",
        "faces",
        "persons",
        "blur",
        "encode",
        "recheck",
        "store",
        "total",
    ]


def test_unknown_frame_is_404(client: TestClient) -> None:
    missing = "00000000-0000-4000-8000-000000000000"
    for path in ("", "/image", "/thumb"):
        assert client.get(f"/api/frames/{missing}{path}").status_code == 404


def test_expired_frames_are_hidden_then_removed_by_retention(
    client: TestClient, db_settings: Settings
) -> None:
    url = db_settings.database_url
    session_id = client.session_id  # type: ignore[attr-defined]
    expired = _upload(client, seed=1)
    kept = _upload(client, seed=2)
    keys = _run(
        _query(
            url,
            "SELECT object_key, thumb_key FROM frames WHERE id = CAST(:f AS uuid)",
            f=expired["id"],
        )
    )[0]
    _run(
        _query(
            url,
            "UPDATE frames SET expires_at = now() - interval '1 second' "
            "WHERE id = CAST(:f AS uuid)",
            f=expired["id"],
        )
    )

    # Hidden immediately, before the retention job has run (expires_at > now filter).
    listing = client.get("/api/frames", params={"session_id": session_id}).json()
    assert [f["id"] for f in listing["items"]] == [kept["id"]] and listing["total"] == 1
    for path in ("", "/image", "/thumb"):
        assert client.get(f"/api/frames/{expired['id']}{path}").status_code == 404

    assert _retention(db_settings) >= 1
    storage = _storage(db_settings)
    for key in keys.values():
        with pytest.raises(ObjectNotFoundError):
            storage.open_stream(key)
    rows = _run(
        _query(url, "SELECT id::text FROM frames WHERE session_id = CAST(:s AS uuid)", s=session_id)
    )
    assert [r["id"] for r in rows] == [kept["id"]]
    # The timings outlive the frame (frame_id set to NULL) for the measurements.
    events = _run(
        _query(
            url,
            "SELECT count(*) AS n, count(frame_id) AS linked FROM pipeline_events "
            "WHERE session_id = CAST(:s AS uuid)",
            s=session_id,
        )
    )[0]
    assert events["n"] == 18 and events["linked"] == 9

    assert _retention(db_settings) == 0  # idempotent
    assert client.get(kept["image_url"]).status_code == 200


def test_retention_finishes_a_run_that_was_interrupted_after_marking(
    client: TestClient, db_settings: Settings
) -> None:
    """Rows left in `deleted` (crash between the steps) are cleaned up by the next run, even
    if their objects are already gone."""
    url = db_settings.database_url
    frame = _upload(client)
    keys = _run(
        _query(
            url,
            "SELECT object_key, thumb_key FROM frames WHERE id = CAST(:f AS uuid)",
            f=frame["id"],
        )
    )[0]
    _storage(db_settings).delete_keys(list(keys.values()))
    _run(
        _query(
            url, "UPDATE frames SET status = 'deleted' WHERE id = CAST(:f AS uuid)", f=frame["id"]
        )
    )

    assert client.get(f"/api/frames/{frame['id']}").status_code == 404
    assert _retention(db_settings) >= 1
    rows = _run(_query(url, "SELECT 1 FROM frames WHERE id = CAST(:f AS uuid)", f=frame["id"]))
    assert rows == []


def test_objects_text_and_embedding_are_stored_shown_and_removed_with_the_frame(
    client: TestClient, db_settings: Settings
) -> None:
    """Stage 1 stores the objects; the enrichment stores text, the embedding and `informative`;
    the detail route shows them; retention removes every row with the frame (rule 4)."""
    url = db_settings.database_url
    chair = Detection("chair", 0.83, Box(100, 300, 200, 300))
    objects = FakePersons([])
    objects.detect = lambda image, labels=None: [chair]  # type: ignore[method-assign]
    pipeline = FramePipeline(
        db_settings,
        Detectors(faces=FakeFaces([]), persons=objects, recheck=FakeRecheck()),
        client.app.state.storage,
        DbFrameSink(client.app.state.session_factory),
        client.app.state.bus,
        client.app.state.analysis,
    )
    result = client.portal.call(
        pipeline.ingest,
        FrameInput(
            session_id=uuid.UUID(client.session_id),  # type: ignore[attr-defined]
            captured_at=datetime.now(UTC),
            jpeg=to_jpeg(sharp_image(seed=7)),
        ),
    )
    assert result.stored
    frame_id = result.frame.id

    detail = client.get(f"/api/frames/{frame_id}").json()
    assert detail["informative"] is True and detail["enhanced"] is False  # it has an object
    assert detail["objects"] == [
        {"label": "chair", "confidence": 0.83, "bbox": {"x": 100, "y": 300, "w": 200, "h": 300}}
    ]
    assert detail["texts"] == [] and detail["has_embedding"] is False

    line = TextBox("Sortie de secours", 0.91, Box(40, 50, 300, 60), None)
    saved = client.portal.call(
        partial(
            DbFrameSink(client.app.state.session_factory).save_enrichment,
            frame_id,
            texts=[line, TextBox("Entrée", 0.77, Box(40, 150, 120, 50), "fr")],
            embedding=[0.1] * 512,
            embedding_model="clip-ViT-B-32",
            informative=True,
            events=[],
        )
    )
    assert saved is True
    detail = client.get(f"/api/frames/{frame_id}").json()
    assert [t["text"] for t in detail["texts"]] == ["Sortie de secours", "Entrée"]
    assert detail["texts"][1]["language"] == "fr" and detail["texts"][0]["language"] is None
    assert detail["texts"][0]["bbox"] == {"x": 40, "y": 50, "w": 300, "h": 60}
    assert detail["has_embedding"] is True
    listed = client.get("/api/frames", params={"session_id": client.session_id}).json()  # type: ignore[attr-defined]
    assert listed["items"][0]["informative"] is True

    # trigram search and vector distance work on the stored rows (indexes from migration 0003)
    fuzzy = _run(
        _query(
            url,
            "SELECT text FROM ocr_results WHERE frame_id = CAST(:f AS uuid) "
            "AND text % 'sortie secour' ORDER BY similarity(text, 'sortie secour') DESC",
            f=str(frame_id),
        )
    )
    assert [r["text"] for r in fuzzy] == ["Sortie de secours"]
    near = _run(
        _query(
            url,
            "SELECT (embedding <=> CAST(:v AS vector)) AS distance FROM frame_embeddings "
            "WHERE frame_id = CAST(:f AS uuid)",
            f=str(frame_id),
            v="[" + ",".join(["0.1"] * 512) + "]",
        )
    )
    assert near[0]["distance"] == pytest.approx(0.0, abs=1e-5)

    # retention: everything derived from the frame goes with it
    _run(
        _query(
            url,
            "UPDATE frames SET expires_at = now() - interval '1 second' "
            "WHERE id = CAST(:f AS uuid)",
            f=str(frame_id),
        )
    )
    assert _retention(db_settings) >= 1
    for table in ("detected_objects", "ocr_results", "frame_embeddings"):
        rows = _run(
            _query(
                url,
                f"SELECT count(*) AS n FROM {table} WHERE frame_id = CAST(:f AS uuid)",
                f=str(frame_id),
            )
        )
        assert rows[0]["n"] == 0, table

    # an enrichment that arrives after the frame is gone writes nothing for it
    late = client.portal.call(
        partial(
            DbFrameSink(client.app.state.session_factory).save_enrichment,
            frame_id,
            texts=[line],
            embedding=[0.1] * 512,
            embedding_model="clip-ViT-B-32",
            informative=True,
            events=[],
        )
    )
    assert late is False
