"""Application settings, loaded from the repository's root `.env` (see `.env.example`).

Every tunable threshold lives here so it can be adjusted from evaluation data without code
changes. Secrets are `SecretStr` so they never show up in logs or reprs.
"""

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

if TYPE_CHECKING:  # only for the types of Settings.head_rule / keeper_rule (no import cycle)
    from app.processing.faces import HeadRule
    from app.processing.keeper import KeeperRule
    from app.streaming.obstacles import ObstacleRule

# backend/app/core/config.py -> repository root
REPO_ROOT = Path(__file__).resolve().parents[3]

VisionProviderName = Literal["gemini", "ollama", "mock"]
Device = Literal["cpu", "cuda"]


class Thresholds(BaseModel):
    """Starting thresholds from CLAUDE.md; tune with eval data."""

    quality_resize_px: int = 640
    blur_min_laplacian_var: float = 100.0
    brightness_min: float = 40.0
    brightness_max: float = 220.0
    # Recoverable bands (starting values, to tune): between the reject limit and the normal
    # limit a frame is enhanced instead of rejected — CLAHE when dark, unsharp mask when soft.
    brightness_reject_below: float = 20.0
    blur_reject_below: float = 60.0
    phash_min_hamming_distance: int = 10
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

    # access control: when set, every HTTP and WebSocket request must carry this token
    # (core/auth.py). Always set it before exposing the backend through a tunnel.
    api_token: SecretStr = SecretStr("")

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
    # Exactly one Gemini request per question, no retries. A 429, a timeout or any error gives
    # an honest "I can't answer right now". The server refuses BEFORE calling Gemini when
    # GEMINI_RATE_PER_MINUTE requests were sent in the last 60 s or GEMINI_DAILY_LIMIT today
    # (Google's quota day: midnight to midnight Pacific time).
    gemini_timeout_s: float = Field(default=12.0, gt=0)
    gemini_rate_per_minute: int = Field(default=15, ge=1)
    gemini_daily_limit: int = Field(default=500, ge=1)
    # Only after a 503 (Google overloaded): ONE more request, after this delay, if at least
    # GEMINI_RETRY_MIN_TIME_S of the timeout is left and the quota allows it. Never on a 429.
    gemini_retry_on_503: bool = True
    gemini_retry_delay_s: float = Field(default=0.5, ge=0)
    gemini_retry_min_time_s: float = Field(default=3.0, ge=0)
    # How long Gemini may "think" before answering (0.8.1): minimal | low | medium | high, or
    # empty for the model's default. Unset, a 3.x model chose for itself and took 7-10 s on
    # some short "now" questions (Nov 26). Minimal keeps answers fast; measure with
    # `scripts.evaluate --gemini` (correct answers must not drop).
    gemini_thinking_level: Literal["", "minimal", "low", "medium", "high"] = "minimal"

    # The spoken answer by ElevenLabs (0.9.1, assistant/tts.py). Without a key the phone speaks
    # with its own voice. Free plan: non-commercial, attribution "Voice by ElevenLabs".
    elevenlabs_api_key: SecretStr = SecretStr("")
    elevenlabs_voice_id: str = "EXAVITQu4vr4xnSDxMaL"  # premade voice "Sarah" (en + fr)
    elevenlabs_model: str = "eleven_flash_v2_5"  # lowest latency with English and French
    elevenlabs_output_format: str = "mp3_22050_32"
    elevenlabs_timeout_s: float = Field(default=3.0, gt=0)
    # Characters sent per day (since local midnight); above it no call, the phone speaks.
    elevenlabs_daily_char_limit: int = Field(default=3000, ge=0)

    # questions (assistant)
    # "now" questions use the newest blurred live picture only if it is at most this old.
    now_max_age_s: float = Field(default=2.0, gt=0)
    # "past" questions: images sent to the vision model (the top search hits).
    assistant_max_images: int = Field(default=5, ge=1, le=5)
    question_max_chars: int = Field(default=500, ge=10)

    # voice questions (faster-whisper; WHISPER_MODEL = small | base, folder faster-whisper-<name>)
    question_max_audio_bytes: int = Field(default=2 * 1024 * 1024, gt=0)
    question_max_audio_s: float = Field(default=30.0, gt=0)
    stt_threads: int = Field(default=4, ge=1)  # a question is short and rare: use more cores
    stt_beam_size: int = Field(default=1, ge=1, le=5)  # 1 = greedy (fastest)
    # "I didn't catch that" when the transcript is empty, its mean token log-probability is
    # below this, or Whisper's no-speech probability is above STT_MAX_NO_SPEECH_PROB.
    stt_min_avg_logprob: float = -1.0
    stt_max_no_speech_prob: float = Field(default=0.6, ge=0, le=1)
    # Hint phrases given to Whisper before the audio (faster-whisper "hotwords"): they make the
    # words this app hears often more likely ("pass" was heard as "press", "is" as "in", Nov
    # 26). Questions in that language only; both when Whisper detects the language. Empty =
    # no hint. "press" and "button" are in the list on purpose, so they are not lost either.
    stt_hints_en: str = (
        "What is in front of me? What is written on the sign? Can I pass, is the door open or "
        "closed? Which button do I press? What key is this? Can you repeat that?"
    )
    stt_hints_fr: str = (
        "Qu'est-ce qu'il y a devant moi ? Qu'est-ce qui est écrit sur le panneau ? Est-ce que "
        "je peux passer, la porte est-elle ouverte ou fermée ? Sur quel bouton j'appuie ? "
        "Tu peux répéter ?"
    )

    # search (retrieval/search.py): total = w_text*text + w_vector*vector + w_recency*recency.
    # A frame without OCR text has text = 0 and still ranks by meaning and time.
    text_clip_model: str = "clip-ViT-B-32-multilingual-v1"  # folder under MODELS_DIR
    search_weight_text: float = Field(default=0.4, ge=0)
    search_weight_vector: float = Field(default=0.4, ge=0)
    search_weight_recency: float = Field(default=0.2, ge=0)
    # Text-to-image cosine of CLIP sits around 0.15-0.35; it is rescaled to 0-1 between these.
    search_vector_floor: float = 0.15
    search_vector_ceiling: float = 0.35
    search_recency_half_life_s: float = Field(default=300.0, gt=0)  # recency 0.5 after 5 min
    search_max_scan: int = Field(default=2000, ge=10)  # newest visible frames scored per search
    # Best total below this: the evidence counts as weak (the answer must say "I'm not sure").
    search_weak_below: float = Field(default=0.35, ge=0)

    # models
    # base on the office CPU (0.65-1.3 s per question; small 2.5 s); small or larger on a GPU
    whisper_model: str = "base"
    # Arabic OCR (0.13.1): a second EasyOCR recognizer (Arabic + English) on the same boxes,
    # only while the phone's language is Arabic. Off by default (Nov 30): with it, live blur
    # p95 went from 592 to 1096 ms on the simulated phone. Off = the Arabic model is not loaded.
    arabic_ocr_enabled: bool = False
    # Arabic questions only (0.12.0): a CTranslate2 folder under MODELS_DIR. Default: the
    # dialectal fine-tune of whisper-small (oddadmix/whisper-small-arabic-dialectal, int8).
    # "faster-whisper-small" is the fallback (stock small with language="ar"); empty = Arabic
    # uses WHISPER_MODEL too. English and French always use WHISPER_MODEL.
    whisper_arabic_model: str = "whisper-small-arabic-dialectal-ct2"
    device: Device = "cpu"
    yolo_model: str = "yolo11n.pt"

    # processing
    # All processing is on the server: it samples the live stream this many times per second.
    server_sample_fps: float = Field(default=1.0, gt=0)
    frame_retention_minutes: int = Field(default=30, gt=0)
    thresholds: Thresholds = Thresholds()

    # model weights (models/download_models.py); directory relative to the repository root
    models_dir: str = "models/weights"
    yunet_model: str = "face_detection_yunet_2023mar.onnx"

    # face blur (rule 3). The detector threshold is deliberately low: a false positive only
    # blurs a patch of the image, a miss would store a face.
    face_score_threshold: float = Field(default=0.4, gt=0, lt=1)
    # Re-check: the exact JPEG that will be stored is decoded and searched again at this lower
    # threshold; anything found is blurred too (at most face_recheck_max_rounds times), and a
    # frame that still shows a face after that is dropped.
    face_recheck_threshold: float = Field(default=0.3, gt=0, lt=1)
    face_recheck_max_rounds: int = Field(default=2, ge=1, le=5)
    face_box_padding: float = Field(default=0.25, ge=0)  # added on every side of a face box
    # Gaussian sigma as a fraction of the padded box's long side (kernel scales with the face).
    face_blur_strength: float = Field(default=0.2, gt=0)
    person_confidence: float = Field(default=0.25, gt=0, lt=1)
    # Backup: blurred top part of a YOLO `person` box that has no detected face inside.
    person_head_fraction: float = Field(default=0.30, gt=0, le=1)
    # No head-area backup for a person box that touches a side edge AND the bottom edge
    # with its top in the lower part of the frame: a hand holding something up to the
    # camera (processing/faces.py HeadRule). Faces are always blurred.
    person_head_skip_hand_at_edge: bool = True
    person_head_edge_margin: float = Field(default=0.02, ge=0, lt=0.5)
    person_head_skip_top_below: float = Field(default=0.40, ge=0, le=1)

    # Keeper exception (0.10.0, processing/keeper.py): the one enrolled, consenting keeper's
    # face may stay unblurred — only on a very confident SFace match. Off until switched on.
    sface_model: str = "face_recognition_sface_2021dec.onnx"
    keeper_min_cosine: float = Field(default=0.50, gt=0, lt=1)  # OpenCV recommends 0.363
    keeper_min_matches: int = Field(default=2, ge=1, le=5)  # of the 3-5 enrolled faces
    keeper_min_face_px: int = Field(default=60, ge=20)  # smaller faces are always blurred
    keeper_min_face_score: float = Field(default=0.8, gt=0, lt=1)  # YuNet score
    keeper_min_photos: int = Field(default=3, ge=1)
    keeper_max_photos: int = Field(default=5, ge=1)
    keeper_photo_max_bytes: int = Field(default=8 * 1024 * 1024, gt=0)

    # Obstacle warnings (0.11.0, streaming/obstacles.py), from the live filter's YOLO result.
    obstacle_classes: list[str] = [
        "person",
        "car",
        "bicycle",
        "motorcycle",
        "bus",
        "truck",
        "chair",
        "bench",
        "dog",
    ]
    obstacle_min_area: float = Field(default=0.15, gt=0, le=1)  # of the frame, centre third
    obstacle_min_growth: float = Field(default=0.30, gt=0)  # area growth ...
    obstacle_growth_pictures: int = Field(default=3, ge=1, le=10)  # ... over this many pictures
    obstacle_approach_min_area: float = Field(default=0.05, ge=0, le=1)  # ... from this size on
    obstacle_cooldown_s: float = Field(default=8.0, ge=0)  # per class

    @property
    def obstacle_rule(self) -> "ObstacleRule":
        from app.streaming.obstacles import ObstacleRule

        return ObstacleRule(
            classes=frozenset(self.obstacle_classes),
            min_confidence=self.object_store_confidence,
            min_area=self.obstacle_min_area,
            min_growth=self.obstacle_min_growth,
            growth_pictures=self.obstacle_growth_pictures,
            approach_min_area=self.obstacle_approach_min_area,
            cooldown_s=self.obstacle_cooldown_s,
        )

    @property
    def world_obstacle_rule(self) -> "ObstacleRule":
        """Part 1's rules for doors, stairs and poles found on keyframes (0.13.0)."""
        from app.streaming.obstacles import ObstacleRule

        return ObstacleRule(
            classes=frozenset(self.world_warn_classes),
            min_confidence=self.world_min_confidence,
            min_area=self.obstacle_min_area,
            min_growth=self.obstacle_min_growth,
            growth_pictures=self.obstacle_growth_pictures,
            approach_min_area=self.obstacle_approach_min_area,
            cooldown_s=self.obstacle_cooldown_s,
        )

    @property
    def keeper_rule(self) -> "KeeperRule":
        from app.processing.keeper import KeeperRule

        return KeeperRule(
            min_cosine=self.keeper_min_cosine,
            min_matches=self.keeper_min_matches,
            min_face_px=self.keeper_min_face_px,
            min_face_score=self.keeper_min_face_score,
        )

    @property
    def head_rule(self) -> "HeadRule":
        from app.processing.faces import HeadRule

        return HeadRule(
            enabled=self.person_head_skip_hand_at_edge,
            edge_margin=self.person_head_edge_margin,
            top_below=self.person_head_skip_top_below,
        )

    # objects: a non-person detection is stored when its confidence reaches this value
    # (persons use PERSON_CONFIDENCE, because they drive the head-area blur)
    object_store_confidence: float = Field(default=0.4, gt=0, lt=1)
    # YOLO-World on keyframes (0.13.0, processing/world.py): doors, stairs, paper, signs,
    # poles; its own worker, on the stored blurred image, never on live pictures.
    # Off by default (Nov 30): with YOLO-World in the server process, live blur p95 went from
    # 592 to 1572 ms. Off = nothing is loaded and nothing changes (WORLD_DETECTION_ENABLED).
    world_detection_enabled: bool = False
    world_model: str = "yolov8s-worldv2-seesay.pt"  # models/make_world_model.py
    world_min_confidence: float = Field(default=0.2, gt=0, lt=1)
    # In its own process limited to one thread (processing/world_process.py); false = in the
    # server process (measured too slow for the live view, Nov 30).
    world_separate_process: bool = True
    world_imgsz: int = Field(default=640, ge=320, le=1280)
    world_warn_classes: list[str] = ["door", "stairs", "pole"]  # paper and sign: search only
    # Older keyframes do not warn. 4 s (Dec 1): on the office CPU a keyframe is 2.5-3.5 s old
    # when YOLO-World has finished with it, so 2 s let no door / stairs warning through.
    world_warning_max_age_s: float = Field(default=4.0, gt=0)

    # enrichment (stage 2: OCR + embedding, on its own worker)
    ocr_languages: list[str] = ["en", "fr"]
    ocr_models_subdir: str = "easyocr"  # under MODELS_DIR
    clip_model: str = "clip-ViT-B-32"  # folder under MODELS_DIR and name stored with embeddings
    # Waiting frames; when full the oldest is dropped ("enrichment_skipped").
    enrichment_queue_size: int = Field(default=4, ge=1, le=64)
    # OCR runs on a copy with this long side, boxes scaled back (0 = full size).
    ocr_max_side: int = Field(default=960, ge=0)
    # OCR only when the scene changed since the last OCR'd frame of the session: perceptual-hash
    # distance >= OCR_SCENE_MIN_HAMMING, or a different set of object labels, or
    # OCR_MAX_INTERVAL_S seconds passed. Otherwise "ocr_skipped_unchanged" (embedding still runs).
    ocr_scene_min_hamming: int = Field(default=16, ge=0, le=64)
    ocr_max_interval_s: float = Field(default=10.0, ge=0)

    # keyframe ingestion
    frame_jpeg_quality: int = Field(default=85, ge=40, le=100)
    thumbnail_px: int = Field(default=320, ge=64)  # long side
    # Analysis runs off the event loop. Start with 1 worker; raise to 2 only if the live
    # stream's fps holds. Pending = running + waiting; beyond it POST /api/frames answers 503.
    analysis_workers: int = Field(default=1, ge=1, le=8)
    analysis_queue_size: int = Field(default=8, ge=1)
    # Cap for torch and OpenCV intra-op threads so inference cannot starve the live stream.
    processing_threads: int = Field(default=2, ge=1)
    retention_interval_s: float = Field(default=60.0, gt=0)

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
    # Phone stream: still pictures (JPEG) over WS /ws/publish.
    publish_max_frame_bytes: int = Field(default=4 * 1024 * 1024, gt=0)
    publish_max_side: int = Field(default=1920, ge=160)  # larger pictures are scaled down
    # No frame from the publisher for this long -> a "stream.stalled" event.
    stream_stall_seconds: float = Field(default=3.0, gt=0)
    # A peer connection stuck in "disconnected" this long is closed.
    peer_disconnect_timeout_s: float = Field(default=5.0, gt=0)

    # TLS (paths relative to the repository root)
    tls_cert: str = "infrastructure/certs/server.pem"
    tls_key: str = "infrastructure/certs/server-key.pem"


@lru_cache
def get_settings() -> Settings:
    """Settings singleton (FastAPI dependency; override in tests)."""
    return Settings()
