"""Answers spoken by ElevenLabs (0.9.1): characters sent, credits charged, audio size.

The daily character limit (ELEVENLABS_DAILY_CHAR_LIMIT) sums `tts_chars` since local midnight.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("answers", sa.Column("tts_chars", sa.Integer, nullable=False, server_default=sa.text("0")))
    op.add_column("answers", sa.Column("tts_credits", sa.Integer, nullable=True))
    op.add_column("answers", sa.Column("tts_bytes", sa.Integer, nullable=True))


def downgrade() -> None:
    op.drop_column("answers", "tts_bytes")
    op.drop_column("answers", "tts_credits")
    op.drop_column("answers", "tts_chars")
