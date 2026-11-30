"""System endpoints: health/status for the dashboard and runtime config for the phone."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated, Literal

import psutil
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app import __version__
from app.core.config import IceServer, Settings, Thresholds, get_settings
from app.database.repositories.frames import regions_blurred_since
from app.database.repositories.questions import tts_usage_since
from app.database.session import ping as ping_database

router = APIRouter(prefix="/api/system", tags=["system"])

Probe = Callable[[], Awaitable[float]]
PROBE_TIMEOUT_S = 3.0


class CheckResult(BaseModel):
    ok: bool
    latency_ms: float | None = None
    detail: str | None = None


class Resources(BaseModel):
    cpu_percent: float  # whole machine, % of all cores
    process_cpu_percent: float  # this backend process, % of all cores
    ram_used_mb: int
    ram_total_mb: int
    gpu: str | None = None  # filled in once a CUDA model is loaded


class SystemStatus(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    uptime_s: float
    vision_provider: str
    device: str
    models_loaded: dict[str, bool]
    queue_depth: int
    enrichment_queue_depth: int
    enrichment_skipped: int
    # Gemini requests since midnight Pacific time (Google's quota day) and the configured cap.
    # Counted for every provider so the number is visible; only Gemini is limited by it.
    gemini_requests_today: int | None
    gemini_daily_limit: int
    # Face and head-area regions blurred since local midnight (pipeline_events: blur +
    # re-check), including frames retention has deleted since. None when the database is down.
    faces_blurred_today: int | None = None
    # ElevenLabs voice (0.9.1): "elevenlabs" when a key is set, else "device" (the phone's).
    voice_provider: str = "device"
    elevenlabs_chars_today: int | None = None
    elevenlabs_credits_today: int | None = None
    elevenlabs_daily_char_limit: int = 0
    # YOLO-World on keyframes (0.13.0): switched on (WORLD_DETECTION_ENABLED), and running.
    world_detection_enabled: bool = False
    world_detection_running: bool = False
    world_detection_skipped: int = 0  # keyframes replaced while waiting (queue of one)
    # Arabic OCR (0.13.1): switched on (ARABIC_OCR_ENABLED) and its model loaded.
    arabic_ocr_enabled: bool = False
    arabic_ocr_loaded: bool = False
    resources: Resources
    checks: dict[str, CheckResult]


class SystemConfig(BaseModel):
    """Runtime settings a client may need (sampling rate, thresholds, publish limits)."""

    server_sample_fps: float
    frame_retention_minutes: int
    thresholds: Thresholds
    publish_max_frame_bytes: int
    publish_max_side: int
    ice_servers: list[IceServer]


def get_probes(request: Request) -> dict[str, Probe]:
    """Dependency: async health probes for external services (overridden in tests)."""
    state = request.app.state
    return {
        "database": lambda: ping_database(state.engine),
        "storage": state.storage.ping,
    }


async def _run_probe(probe: Probe) -> CheckResult:
    try:
        async with asyncio.timeout(PROBE_TIMEOUT_S):
            latency = await probe()
        return CheckResult(ok=True, latency_ms=round(latency, 1))
    except Exception as exc:  # report, never raise: status must answer even when deps are down
        return CheckResult(ok=False, detail=f"{type(exc).__name__}: {exc}"[:200])


@router.get("/status", response_model=SystemStatus)
async def system_status(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    probes: Annotated[dict[str, Probe], Depends(get_probes)],
) -> SystemStatus:
    names = list(probes)
    results = await asyncio.gather(*(_run_probe(probes[n]) for n in names))
    checks = dict(zip(names, results, strict=True))
    mem = psutil.virtual_memory()
    state = request.app.state
    try:
        gemini_today: int | None = await state.quota.requests_today()
    except Exception:  # database down: the checks below say so
        gemini_today = None
    try:
        midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        faces_today: int | None = await regions_blurred_since(state.session_factory, midnight)
    except Exception:
        faces_today = None
    try:
        tts_chars, tts_credits = await tts_usage_since(state.session_factory, midnight)
    except Exception:
        tts_chars = tts_credits = None
    return SystemStatus(
        status="ok" if all(c.ok for c in checks.values()) else "degraded",
        version=__version__,
        uptime_s=round(time.monotonic() - state.started_at, 1),
        vision_provider=settings.vision_provider,
        device=settings.device,
        models_loaded=dict(state.models_loaded),
        queue_depth=state.analysis.depth,
        enrichment_queue_depth=state.enrichment.depth,
        enrichment_skipped=state.enrichment.skipped,
        gemini_requests_today=gemini_today,
        gemini_daily_limit=settings.gemini_daily_limit,
        faces_blurred_today=faces_today,
        voice_provider="elevenlabs" if getattr(state, "tts", None) is not None else "device",
        elevenlabs_chars_today=tts_chars,
        elevenlabs_credits_today=tts_credits,
        elevenlabs_daily_char_limit=settings.elevenlabs_daily_char_limit,
        world_detection_enabled=settings.world_detection_enabled,
        world_detection_running=getattr(state, "world", None) is not None,
        world_detection_skipped=getattr(getattr(state, "world", None), "skipped", 0),
        arabic_ocr_enabled=settings.arabic_ocr_enabled,
        arabic_ocr_loaded=bool(getattr(getattr(state, "ocr_reader", None), "has_arabic", False)),
        resources=Resources(
            cpu_percent=psutil.cpu_percent(interval=None),
            process_cpu_percent=round(
                state.process.cpu_percent(interval=None) / (psutil.cpu_count() or 1), 1
            ),
            ram_used_mb=mem.used // 2**20,
            ram_total_mb=mem.total // 2**20,
        ),
        checks=checks,
    )


@router.get("/config", response_model=SystemConfig)
async def system_config(settings: Annotated[Settings, Depends(get_settings)]) -> SystemConfig:
    return SystemConfig(
        server_sample_fps=settings.server_sample_fps,
        frame_retention_minutes=settings.frame_retention_minutes,
        thresholds=settings.thresholds,
        publish_max_frame_bytes=settings.publish_max_frame_bytes,
        publish_max_side=settings.publish_max_side,
        ice_servers=settings.ice_servers,
    )
