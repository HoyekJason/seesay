"""Application settings, loaded from the repository's root `.env` (see `.env.example`).

Every tunable threshold lives here so it can be adjusted from evaluation data without code
changes. Secrets are `SecretStr` so they never show up in logs or reprs.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> repository root
REPO_ROOT = Path(__file__).resolve().parents[3]

Strategy = Literal["server_only", "hybrid", "hybrid_ai"]
VisionProviderName = Literal["gemini", "ollama", "mock"]
Device = Literal["cpu", "cuda"]


class Thresholds(BaseModel):
    """Starting thresholds from CLAUDE.md; tune with eval data. Sent to the phone as-is."""

    quality_resize_px: int = 640
    blur_min_laplacian_var: float = 100.0
    brightness_min: float = 40.0
    brightness_max: float = 220.0
    clahe_below_brightness: float = 60.0
    phash_min_hamming_distance: int = 10
    keyframe_max_per_second: float = 2.0
    keyframe_min_interval_ms: int = 500
    ocr_keep_confidence: float = 0.4
    ocr_uncertain_below: float = 0.6
    retrieval_top_k: int = 5


class IceServer(BaseModel):
    """One STUN/TURN server (same shape as the browser's RTCIceServer)."""

    urls: str | list[str]
    username: str | None = None
    credential: str | None = None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
    )

    # database
    database_url: str = "postgresql+asyncpg://mmai:mmai@localhost:5432/mmai"

    # object storage (SeaweedFS S3)
    s3_endpoint: str = "http://localhost:8333"
    s3_access_key: SecretStr = SecretStr("")
    s3_secret_key: SecretStr = SecretStr("")
    s3_bucket: str = "frames"

    # vision LLM
    vision_provider: VisionProviderName = "mock"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = ""
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3-vl"

    # models
    whisper_model: str = "small"
    device: Device = "cpu"
    yolo_model: str = "yolo11n.pt"

    # processing
    strategy: Strategy = "hybrid"
    server_sample_fps: float = Field(default=2.0, gt=0)
    frame_retention_minutes: int = Field(default=30, gt=0)
    thresholds: Thresholds = Thresholds()

    # live streaming (WebRTC)
    # LAN only: host candidates are enough, so no ICE servers by default.
    # Env example: ICE_SERVERS='[{"urls": "stun:stun.l.google.com:19302"}]'
    ice_servers: list[IceServer] = []
    # Viewer (dashboard) copies are downscaled so the long side is at most this many pixels
    # (landscape 640x360, portrait 360x640) and rate-limited before encoding. The frame
    # grabber always keeps full-resolution frames.
    viewer_max_width: int = Field(default=640, ge=160)
    viewer_fps: float = Field(default=15.0, gt=0, le=60)
    stream_stats_interval_s: float = Field(default=2.0, gt=0)
    # A peer connection stuck in "disconnected" this long is closed.
    peer_disconnect_timeout_s: float = Field(default=5.0, gt=0)

    # TLS (paths relative to the repository root)
    tls_cert: str = "infrastructure/certs/server.pem"
    tls_key: str = "infrastructure/certs/server-key.pem"


@lru_cache
def get_settings() -> Settings:
    """Settings singleton (FastAPI dependency; override in tests)."""
    return Settings()
