"""FastAPI application.

Heavy models are loaded once here, in the lifespan, never per request. CPU/GPU-heavy work goes
to the worker queue so the event loop (and the live stream) never blocks.
"""

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import psutil
from fastapi import FastAPI

from app import __version__
from app.api import events, sessions, stream, system
from app.core.config import Settings, get_settings
from app.core.events import EventBus
from app.core.logging import configure_logging
from app.database.session import create_engine, create_session_factory
from app.storage.s3 import S3Storage
from app.streaming.manager import StreamManager

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        state = app.state
        state.started_at = time.monotonic()
        state.engine = create_engine(settings.database_url)
        state.session_factory = create_session_factory(state.engine)
        state.storage = S3Storage(
            endpoint=settings.s3_endpoint,
            access_key=settings.s3_access_key.get_secret_value(),
            secret_key=settings.s3_secret_key.get_secret_value(),
            bucket=settings.s3_bucket,
        )
        state.models_loaded = {}  # filled as each model module is added
        state.bus = EventBus()
        state.streams = StreamManager(settings, state.bus)
        state.streams.start()
        state.process = psutil.Process()
        psutil.cpu_percent(interval=None)  # prime the CPU counters for /status
        state.process.cpu_percent(interval=None)
        logger.info(
            "backend %s started: strategy=%s provider=%s device=%s",
            __version__,
            settings.strategy,
            settings.vision_provider,
            settings.device,
        )
        try:
            yield
        finally:
            await state.streams.shutdown()  # close every peer connection
            await state.engine.dispose()
            logger.info("backend stopped")

    app = FastAPI(
        title="An AI That Describes the World Out Loud", version=__version__, lifespan=lifespan
    )
    app.dependency_overrides[get_settings] = lambda: settings
    app.include_router(system.router)
    app.include_router(sessions.router)
    app.include_router(stream.router)
    app.include_router(events.router)
    return app


configure_logging()
app = create_app()
