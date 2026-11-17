"""Questions, answers and the frames each answer used.

Kept for the evaluation (they do not expire with the frames). When a source frame is deleted
by retention, `answer_sources.frame_id` becomes NULL (ON DELETE SET NULL) and the row keeps its
rank, score and capture time: deleting a frame is never blocked.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "questions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        # The session may be deleted; the question stays for the evaluation.
        sa.Column("session_id", UUID(as_uuid=True),
                  sa.ForeignKey("sessions.id", ondelete="SET NULL")),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("language", sa.String(8), nullable=False),  # en | fr
        sa.Column("intent", sa.String(10), nullable=False),  # now | past
        sa.Column("route_keyword", sa.String(40)),  # the keyword that decided "past", if any
        sa.Column("input", sa.String(10), nullable=False, server_default="text"),  # text | voice
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.CheckConstraint("intent IN ('now', 'past')", name="ck_questions_intent"),
    )
    op.create_index("ix_questions_asked_at", "questions", ["asked_at"])

    op.create_table(
        "answers",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("question_id", UUID(as_uuid=True),
                  sa.ForeignKey("questions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("text", sa.Text, nullable=False),  # what is spoken: after the safety filter
        sa.Column("model_text", sa.Text),  # the provider's own text, before the filter
        sa.Column("uncertain", sa.Boolean, nullable=False),
        # ok | no_live_frame | no_evidence | rate_limited | daily_limit | provider_error
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("error", sa.Text),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model", sa.String(80)),
        # Set when a request was sent to a paid / quota-limited provider (Gemini): the daily
        # and per-minute counts are read from this column.
        sa.Column("provider_requested_at", sa.DateTime(timezone=True)),
        sa.Column("safety_rewritten", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("latency", JSONB, nullable=False),  # ms per step
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )
    op.create_index("ix_answers_question_id", "answers", ["question_id"])
    op.create_index("ix_answers_provider_requested_at", "answers", ["provider_requested_at"])

    op.create_table(
        "answer_sources",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("answer_id", UUID(as_uuid=True),
                  sa.ForeignKey("answers.id", ondelete="CASCADE"), nullable=False),
        # NULL for the live picture (never stored) and once retention deleted the frame.
        sa.Column("frame_id", UUID(as_uuid=True),
                  sa.ForeignKey("frames.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(10), nullable=False),  # stored | live
        sa.Column("captured_at", sa.DateTime(timezone=True)),
        sa.Column("rank", sa.Integer, nullable=False),
        sa.Column("score", sa.Float),  # total search score (NULL for the live picture)
        sa.Column("score_parts", JSONB),  # text, vector, recency, ...
        sa.CheckConstraint("kind IN ('stored', 'live')", name="ck_answer_sources_kind"),
    )
    op.create_index("ix_answer_sources_answer_id", "answer_sources", ["answer_id"])
    op.create_index("ix_answer_sources_frame_id", "answer_sources", ["frame_id"])


def downgrade() -> None:
    op.drop_table("answer_sources")
    op.drop_table("answers")
    op.drop_table("questions")
