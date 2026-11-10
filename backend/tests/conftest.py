"""Shared fixtures. Tests never need Docker, a GPU, the phone or the internet."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.api.system import get_probes
from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def settings() -> Settings:
    # _env_file=None: ignore the developer's real .env so tests are deterministic.
    # models_dir points at a folder without weights: no model is loaded, so these tests stay
    # fast and need no downloads (the pipeline then refuses to store, which is the real rule).
    return Settings(
        _env_file=None, strategy="hybrid", vision_provider="mock", models_dir="models/none"
    )


def make_client(settings: Settings, probes: dict) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_probes] = lambda: probes
    return TestClient(app)


async def _ok() -> float:
    return 1.5


async def _down() -> float:
    raise ConnectionError("connection refused")


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with make_client(settings, {"database": _ok, "storage": _ok}) as c:
        yield c


@pytest.fixture
def degraded_client(settings: Settings) -> Iterator[TestClient]:
    with make_client(settings, {"database": _ok, "storage": _down}) as c:
        yield c
