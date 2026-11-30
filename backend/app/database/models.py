"""SQLAlchemy ORM models. Alembic migrations are the source of truth for the schema;
these models must match them.

Tables are added module by module (frames, detections, OCR, embeddings, questions, ...).
"""

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Device(Base):
    """A phone that streams to the server (no personal data: a label and the user agent)."""

    __tablename__ = "devices"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    label: Mapped[str | None] = mapped_column(String(100))
    user_agent: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    sessions: Mapped[list["Session"]] = relationship(back_populates="device")


class Session(Base):
    """One streaming session. `strategy` is always `server_only` now (column kept, no migration)."""

    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint(
            "strategy IN ('server_only', 'hybrid', 'hybrid_ai')", name="ck_sessions_strategy"
        ),
        CheckConstraint("status IN ('active', 'ended')", name="ck_sessions_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL"), index=True
    )
    strategy: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10), server_default=text("'active'"))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    device: Mapped[Device | None] = relationship(back_populates="sessions")


class Frame(Base):
    """One stored keyframe. The image itself lives in SeaweedFS and is ALWAYS face-blurred
    (rule 3); this row holds the object keys and metadata. Deleted by the retention job once
    `expires_at` has passed (rule 4)."""

    __tablename__ = "frames"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'deleted')", name="ck_frames_status"),
        CheckConstraint("source IN ('phone', 'server')", name="ck_frames_source"),
        Index("ix_frames_session_captured", "session_id", "captured_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sessions.id", ondelete="CASCADE")
    )
    source: Mapped[str] = mapped_column(String(10))  # phone upload | server sampling
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    bucket: Mapped[str] = mapped_column(String(63))
    object_key: Mapped[str] = mapped_column(Text)
    thumb_key: Mapped[str] = mapped_column(Text)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    size_bytes: Mapped[int] = mapped_column(Integer)  # stored (blurred) JPEG
    blur_score: Mapped[float] = mapped_column(Float)  # server-side Laplacian variance
    brightness: Mapped[float] = mapped_column(Float)
    phash: Mapped[str] = mapped_column(String(16))  # 64-bit perceptual hash, hex
    enhanced: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # OCR text or at least one detected object (set at storage, updated by the enrichment).
    informative: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    faces_blurred: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    status: Mapped[str] = mapped_column(String(10), server_default=text("'active'"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # Keeper exception (0.10.0): the one enrolled keeper's face is left unblurred in the stored
    # image, in these padded boxes [[x, y, w, h], ...]; a vision model gets them blurred.
    keeper_visible: Mapped[bool] = mapped_column(Boolean, server_default=false())
    keeper_boxes: Mapped[list | None] = mapped_column(JSONB)


class PipelineEvent(Base):
    """One timed pipeline step — the raw data for the performance measurements
    comparison. Survives the frame it belongs to: `frame_id` becomes NULL on retention."""

    __tablename__ = "pipeline_events"
    __table_args__ = (Index("ix_pipeline_events_session_created", "session_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sessions.id", ondelete="CASCADE")
    )
    frame_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("frames.id", ondelete="SET NULL"), index=True
    )
    step: Mapped[str] = mapped_column(String(30))
    strategy: Mapped[str] = mapped_column(String(20))
    bytes: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[float | None] = mapped_column(Float)
    kept: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[dict | None] = mapped_column(JSONB)  # rejection reason, counters, scores
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DetectedObject(Base):
    """One object YOLO found in a frame (all classes). Deleted with its frame."""

    __tablename__ = "detected_objects"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    frame_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("frames.id", ondelete="CASCADE"), index=True
    )
    label: Mapped[str] = mapped_column(String(50), index=True)
    confidence: Mapped[float] = mapped_column(Float)
    bbox: Mapped[dict] = mapped_column(JSONB)  # {"x", "y", "w", "h"} in image pixels
    # Which detector (0.13.0): "yolo" (the pipeline's COCO model) or "world" (YOLO-World on
    # keyframes: door, stairs, paper, sign, pole).
    source: Mapped[str] = mapped_column(String(10), server_default=text("'yolo'"))


class OcrResult(Base):
    """One line of text read in a frame. Deleted with its frame."""

    __tablename__ = "ocr_results"
    __table_args__ = (
        Index(
            "ix_ocr_results_text_trgm",
            "text",
            postgresql_using="gin",
            postgresql_ops={"text": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    frame_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("frames.id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    bbox: Mapped[dict] = mapped_column(JSONB)
    language: Mapped[str | None] = mapped_column(String(8))


class FrameEmbedding(Base):
    """CLIP embedding of the STORED (face-blurred) image. Deleted with its frame."""

    __tablename__ = "frame_embeddings"
    __table_args__ = (
        Index(
            "ix_frame_embeddings_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    frame_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("frames.id", ondelete="CASCADE"), primary_key=True
    )
    model: Mapped[str] = mapped_column(String(60))
    embedding: Mapped[list[float]] = mapped_column(Vector(512))


class Question(Base):
    """A question asked by voice or text. Kept for the evaluation (does not expire)."""

    __tablename__ = "questions"
    __table_args__ = (
        CheckConstraint("intent IN ('now', 'past', 'repeat', 'none')", name="ck_questions_intent"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sessions.id", ondelete="SET NULL")
    )
    text: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(8))
    intent: Mapped[str] = mapped_column(String(10))
    route_keyword: Mapped[str | None] = mapped_column(String(40))
    input: Mapped[str] = mapped_column(String(10), server_default="text")  # | voice
    # Voice only: Whisper model, language (given or detected + probability), confidence.
    stt: Mapped[dict | None] = mapped_column(JSONB)
    asked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class Answer(Base):
    """The spoken answer (after the safety filter), how it was produced and how long each step
    took. `provider_requested_at` is set when a quota-limited provider (Gemini) was called."""

    __tablename__ = "answers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    question_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("questions.id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str] = mapped_column(Text)
    model_text: Mapped[str | None] = mapped_column(Text)
    uncertain: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(20))
    error: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str | None] = mapped_column(String(80))
    provider_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    # Requests sent to a quota-limited provider for this answer: 0, 1, or 2 after a 503 retry.
    provider_requests: Mapped[int] = mapped_column(Integer, server_default="0")
    # Spoken by ElevenLabs (0.9.1): characters sent, credits charged (its character-cost
    # header), audio size. 0 / None when the phone spoke with its own voice.
    tts_chars: Mapped[int] = mapped_column(Integer, server_default="0")
    tts_credits: Mapped[int | None] = mapped_column(Integer)
    tts_bytes: Mapped[int | None] = mapped_column(Integer)
    safety_rewritten: Mapped[bool] = mapped_column(Boolean, server_default=false())
    latency: Mapped[dict] = mapped_column(JSONB)
    # The phone's own timings for this answer (POST /api/questions/{answer_id}/timings).
    client_latency: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AnswerSource(Base):
    """A frame an answer used. `frame_id` is NULL for the live picture (never stored) and once
    retention deleted the frame; rank, score and capture time stay."""

    __tablename__ = "answer_sources"
    __table_args__ = (CheckConstraint("kind IN ('stored', 'live')", name="ck_answer_sources_kind"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    answer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("answers.id", ondelete="CASCADE"), index=True
    )
    frame_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("frames.id", ondelete="SET NULL"), index=True
    )
    kind: Mapped[str] = mapped_column(String(10))
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rank: Mapped[int] = mapped_column(Integer)
    score: Mapped[float | None] = mapped_column(Float)
    score_parts: Mapped[dict | None] = mapped_column(JSONB)


class Keeper(Base):
    """The one enrolled keeper (0.10.0, CLAUDE.md rule 3): a name, the time consent was given
    and whether the keeper exception is on. Never a photo. At most one row."""

    __tablename__ = "keepers"
    __table_args__ = (Index("ux_keepers_single", text("(true)"), unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    exception_enabled: Mapped[bool] = mapped_column(Boolean, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KeeperEmbedding(Base):
    """One SFace embedding of the keeper, one per enrolment photo (the photo is not kept).
    The ONLY face embeddings ever stored: nobody else's are."""

    __tablename__ = "keeper_embeddings"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    keeper_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("keepers.id", ondelete="CASCADE"), index=True
    )
    model: Mapped[str] = mapped_column(String(60))
    embedding: Mapped[list[float]] = mapped_column(Vector(128))
