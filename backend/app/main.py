"""FastAPI application.

Heavy models are loaded once here, in the lifespan, never per request. CPU/GPU-heavy work goes
to the worker queue so the event loop (and the live stream) never blocks.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import psutil
from fastapi import FastAPI

from app import __version__
from app.api import (
    auth,
    events,
    frames,
    keeper,
    phone,
    publish,
    questions,
    sessions,
    stream,
    system,
)
from app.assistant.llm import build_provider
from app.assistant.quota import GeminiQuota
from app.assistant.service import QuestionService
from app.assistant.tts import build_tts
from app.core.auth import TokenAuthMiddleware
from app.core.config import Settings, get_settings
from app.core.events import EventBus
from app.core.logging import configure_logging
from app.database.repositories import keeper as keeper_repo
from app.database.repositories.frames import DbFrameSink
from app.database.repositories.questions import count_requests_since
from app.database.session import create_engine, create_session_factory
from app.processing.keeper import Keeper, KeeperGate
from app.processing.loader import (
    load_detectors,
    load_enrichers,
    load_text_embedder,
    load_transcriber,
    load_world_detector,
)
from app.processing.pipeline import FramePipeline
from app.storage.s3 import S3Storage
from app.streaming.alerts import AlertBook
from app.streaming.manager import StreamManager
from app.streaming.obstacles import ObstacleMonitor
from app.streaming.phone_settings import PhoneSettingsHub
from app.workers.analysis import AnalysisQueue
from app.workers.enrichment import EnrichmentQueue, OcrPolicy
from app.workers.retention import RetentionJob
from app.workers.sampler import ServerSampler
from app.workers.world import WorldQueue

logger = logging.getLogger(__name__)


class Pausers:
    """Pause several background workers together while a question is answered."""

    def __init__(self, *workers) -> None:
        self._workers = [w for w in workers if w is not None]

    def pause(self) -> None:
        for worker in self._workers:
            worker.pause()

    def resume(self) -> None:
        for worker in self._workers:
            worker.resume()


async def _load_keeper(state) -> None:
    """The enrolled keeper (0.10.0) into the gate. If the database cannot be read the gate
    stays empty: everyone is blurred, which is the safe side."""
    try:
        async with state.session_factory() as db:
            loaded = await keeper_repo.load(db)
    except Exception as exc:
        logger.warning("keeper not loaded (database unavailable?): everyone is blurred: %s", exc)
        return
    if loaded is not None and len(loaded[1]):
        row, vectors = loaded
        state.keeper.set_keeper(Keeper(row.name, vectors, row.exception_enabled))
        logger.info("keeper loaded: exception %s", "on" if row.exception_enabled else "off")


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
        state.bus = EventBus()
        # Models are loaded once, here (seconds) — in a thread so startup stays responsive.
        # If one is missing the backend still runs, but the pipeline stores nothing (rule 3).
        detectors = await asyncio.to_thread(load_detectors, settings)
        state.detectors = detectors
        # Keeper exception (0.10.0): off and empty until a keeper is loaded and switched on.
        state.keeper = KeeperGate(
            detectors.recognizer,
            settings.keeper_rule,
            detectors.recheck,
            padding=settings.face_box_padding,
            strength=settings.face_blur_strength,
            max_rounds=settings.face_recheck_max_rounds,
        )
        await _load_keeper(state)
        enrichers = await asyncio.to_thread(load_enrichers, settings)
        state.ocr_reader = enrichers.reader  # for the status: is the Arabic pass loaded
        state.text_embedder, _ = await asyncio.to_thread(load_text_embedder, settings)
        state.transcriber, _ = await asyncio.to_thread(load_transcriber, settings)
        world_detector, state.world_error = await asyncio.to_thread(load_world_detector, settings)
        state.models_loaded = {
            **detectors.loaded(),
            **enrichers.loaded(),
            "clip_text": state.text_embedder is not None,
            "whisper": state.transcriber is not None,
            "yolo_world": world_detector is not None,
        }
        state.analysis = AnalysisQueue(settings.analysis_workers, settings.analysis_queue_size)
        sink = DbFrameSink(state.session_factory)
        # Stage 2 (text + embedding) on its own worker, after a frame is stored.
        state.enrichment = EnrichmentQueue(
            enrichers.reader,
            enrichers.embedder,
            sink,
            state.bus,
            settings.enrichment_queue_size,
            OcrPolicy(
                settings.ocr_max_side,
                settings.ocr_scene_min_hamming,
                settings.ocr_max_interval_s,
            ),
        )
        state.enrichment.start()
        # YOLO-World on stored keyframes (0.13.0): own worker, queue of one.
        state.world = (
            WorldQueue(
                world_detector,
                sink,
                state.bus,
                ObstacleMonitor(settings.world_obstacle_rule),
                settings.world_warning_max_age_s,
            )
            if world_detector is not None
            else None
        )
        if state.world is not None:
            state.world.start()
        state.pipeline = FramePipeline(
            settings,
            detectors,
            state.storage,
            sink,
            state.bus,
            state.analysis,
            state.enrichment,
            state.keeper,
            state.world,
        )
        state.retention = RetentionJob(
            state.session_factory, state.storage, state.bus, settings.retention_interval_s
        )
        state.retention.start()
        state.streams = StreamManager(settings, state.bus, detectors, state.keeper)
        # The phone's settings (relayed over /ws/publish) and SOS alerts, in memory (0.9.0).
        state.phone = PhoneSettingsHub(state.bus)
        state.alerts = AlertBook(state.bus)
        state.streams.on_obstacle = state.phone.notify  # obstacle warnings to the phone (0.11.0)
        # Arabic OCR (0.13.1) only while the phone's language is Arabic
        state.enrichment.arabic_wanted = lambda: (
            (state.phone.settings or {}).get("questionLanguage") == "ar"
        )
        if state.world is not None:  # keyframe warnings (0.13.0): same phone, same recent list
            state.world.on_obstacle = state.phone.notify
            state.world.recent = state.streams.obstacles.recent
        state.streams.start()
        # All processing is on the server: it samples the live stream into the pipeline.
        state.sampler = ServerSampler(state.streams, state.pipeline, settings.server_sample_fps)
        state.sampler.start()
        # Questions: one provider (mock or Gemini); Gemini's quota is checked before each call.
        state.provider = build_provider(settings)
        state.tts = build_tts(settings)
        state.quota = GeminiQuota(
            settings.gemini_rate_per_minute,
            settings.gemini_daily_limit,
            lambda since: count_requests_since(state.session_factory, since),
        )
        state.questions = QuestionService(
            settings,
            state.session_factory,
            state.storage,
            state.streams,
            state.text_embedder,
            state.provider,
            state.quota,
            state.bus,
            state.transcriber,
            # OCR and (0.13.0) YOLO-World are paused while a question is answered
            Pausers(state.enrichment, state.world),
            state.tts,  # ElevenLabs voice (0.9.1), None without a key
            state.keeper,  # the keeper's name as text when recognised (0.10.0)
            # the phone's Arabic style (0.13.2); "standard" until the phone reports one
            arabic_style=lambda: (state.phone.settings or {}).get("arabicStyle", "standard"),
        )
        state.process = psutil.Process()
        psutil.cpu_percent(interval=None)  # prime the CPU counters for /status
        state.process.cpu_percent(interval=None)
        logger.info(
            "backend %s started: provider=%s device=%s",
            __version__,
            settings.vision_provider,
            settings.device,
        )
        try:
            yield
        finally:
            await state.sampler.stop()
            await state.streams.shutdown()  # close every peer connection
            await state.enrichment.stop()
            if state.world is not None:
                await state.world.stop()
            await state.retention.stop()
            state.analysis.shutdown()
            if state.tts is not None and hasattr(state.tts, "close"):
                await state.tts.close()
            await state.engine.dispose()
            logger.info("backend stopped")

    app = FastAPI(
        title="An AI That Describes the World Out Loud", version=__version__, lifespan=lifespan
    )
    app.dependency_overrides[get_settings] = lambda: settings
    # Shared token on every HTTP and WebSocket request when API_TOKEN is set (core/auth.py).
    app.add_middleware(TokenAuthMiddleware, token=settings.api_token.get_secret_value())
    app.include_router(auth.router)
    app.include_router(system.router)
    app.include_router(sessions.router)
    app.include_router(stream.router)
    app.include_router(publish.router)
    app.include_router(frames.router)
    app.include_router(events.router)
    app.include_router(questions.router)
    app.include_router(phone.router)
    app.include_router(keeper.router)
    return app


configure_logging()
app = create_app()
