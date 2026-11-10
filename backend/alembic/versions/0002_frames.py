"""Keyframes: frames (blurred image keys + metadata, expires_at) and pipeline_events.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "frames",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("session_id", UUID(as_uuid=True),
                  sa.ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("bucket", sa.String(63), nullable=False),
        sa.Column("object_key", sa.Text, nullable=False),
        sa.Column("thumb_key", sa.Text, nullable=False),
        sa.Column("width", sa.Integer, nullable=False),
        sa.Column("height", sa.Integer, nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("blur_score", sa.Float, nullable=False),
        sa.Column("brightness", sa.Float, nullable=False),
        sa.Column("phash", sa.String(16), nullable=False),
        sa.Column("enhanced", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("faces_blurred", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(10), nullable=False, server_default=sa.text("'active'")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('active', 'deleted')", name="ck_frames_status"),
        sa.CheckConstraint("source IN ('phone', 'server')", name="ck_frames_source"),
    )
    op.create_index("ix_frames_session_captured", "frames", ["session_id", "captured_at"])
    op.create_index("ix_frames_expires_at", "frames", ["expires_at"])

    op.create_table(
        "pipeline_events",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("session_id", UUID(as_uuid=True),
                  sa.ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False),
        # SET NULL: the timings must survive the retention of the frame they describe.
        sa.Column("frame_id", UUID(as_uuid=True),
                  sa.ForeignKey("frames.id", ondelete="SET NULL")),
        sa.Column("step", sa.String(30), nullable=False),
        sa.Column("strategy", sa.String(20), nullable=False),
        sa.Column("bytes", sa.Integer),
        sa.Column("duration_ms", sa.Float),
        sa.Column("kept", sa.Boolean, nullable=False),
        sa.Column("detail", JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )
    op.create_index("ix_pipeline_events_session_created", "pipeline_events",
                    ["session_id", "created_at"])
    op.create_index("ix_pipeline_events_frame_id", "pipeline_events", ["frame_id"])


def downgrade() -> None:
    op.drop_index("ix_pipeline_events_frame_id", table_name="pipeline_events")
    op.drop_index("ix_pipeline_events_session_created", table_name="pipeline_events")
    op.drop_table("pipeline_events")
    op.drop_index("ix_frames_expires_at", table_name="frames")
    op.drop_index("ix_frames_session_captured", table_name="frames")
    op.drop_table("frames")
