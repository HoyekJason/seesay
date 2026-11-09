"""POST /api/sessions against the real PostgreSQL (docker compose).

Skipped automatically when the database is not reachable, so `pytest` still passes without
Docker. Every row created here is deleted afterwards.
"""

import asyncio
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import Settings
from app.database.session import create_engine, ping
from app.main import create_app


def _run(coro):
    return asyncio.run(coro)


async def _db_reachable(url: str) -> bool:
    engine = create_engine(url)
    try:
        await ping(engine, timeout_s=2)
        async with engine.connect() as conn:
            return bool(
                await conn.scalar(text("SELECT to_regclass('public.sessions') IS NOT NULL"))
            )
    except Exception:
        return False
    finally:
        await engine.dispose()


async def _query(url: str, sql: str, **params):
    engine = create_engine(url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return result.mappings().all() if result.returns_rows else []
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
def db_settings() -> Settings:
    settings = Settings()  # real .env: DATABASE_URL of the docker compose database
    if not _run(_db_reachable(settings.database_url)):
        pytest.skip("PostgreSQL not reachable or not migrated (docker compose up + alembic)")
    return settings


@pytest.fixture
def client(db_settings: Settings) -> Iterator[TestClient]:
    created_devices: list[str] = []
    app = create_app(db_settings)
    with TestClient(app) as c:
        c.created_devices = created_devices  # type: ignore[attr-defined]
        yield c
    for device_id in created_devices:
        _run(
            _query(
                db_settings.database_url,
                "DELETE FROM sessions WHERE device_id = CAST(:d AS uuid)",
                d=device_id,
            )
        )
        _run(
            _query(
                db_settings.database_url,
                "DELETE FROM devices WHERE id = CAST(:d AS uuid)",
                d=device_id,
            )
        )


def test_first_session_creates_a_device(client: TestClient, db_settings: Settings) -> None:
    res = client.post("/api/sessions", json={"label": "pytest"}, headers={"User-Agent": "pytest"})
    assert res.status_code == 201
    body = res.json()
    client.created_devices.append(body["device_id"])  # type: ignore[attr-defined]
    assert body["strategy"] == db_settings.strategy

    rows = _run(
        _query(
            db_settings.database_url,
            "SELECT d.user_agent, s.status FROM sessions s JOIN devices d "
            "ON d.id = s.device_id WHERE s.id = CAST(:s AS uuid)",
            s=body["id"],
        )
    )
    assert rows == [{"user_agent": "pytest", "status": "active"}]


def test_new_session_ends_the_previous_one(client: TestClient, db_settings: Settings) -> None:
    first = client.post("/api/sessions", json={}).json()
    client.created_devices.append(first["device_id"])  # type: ignore[attr-defined]
    second = client.post("/api/sessions", json={"device_id": first["device_id"]}).json()

    assert second["device_id"] == first["device_id"]
    assert second["id"] != first["id"]
    rows = _run(
        _query(
            db_settings.database_url,
            "SELECT id::text, status, ended_at IS NOT NULL AS ended FROM sessions "
            "WHERE device_id = CAST(:d AS uuid) ORDER BY started_at",
            d=first["device_id"],
        )
    )
    by_id = {r["id"]: r for r in rows}
    assert by_id[first["id"]]["status"] == "ended" and by_id[first["id"]]["ended"]
    assert by_id[second["id"]]["status"] == "active"


def test_unknown_device_id_creates_a_new_device(client: TestClient) -> None:
    res = client.post("/api/sessions", json={"device_id": "00000000-0000-4000-8000-000000000000"})
    assert res.status_code == 201
    client.created_devices.append(res.json()["device_id"])  # type: ignore[attr-defined]
    assert res.json()["device_id"] != "00000000-0000-4000-8000-000000000000"
