"""Voice questions: transcription details, phone-side timings, "not understood" questions.

- questions.stt: Whisper model, language given or detected (+ probability), mean
  log-probability, no-speech probability, audio length. The audio itself is never stored.
- answers.client_latency: the phone's own timings (recording stopped → file ready, upload →
  response, response → speech started, speech length), sent after the answer was spoken.
- questions.intent may be 'none': the transcript was empty or too unsure, nothing was routed
  and no model was called ("I didn't catch that").

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("questions", sa.Column("stt", JSONB))
    op.add_column("answers", sa.Column("client_latency", JSONB))
    op.drop_constraint("ck_questions_intent", "questions", type_="check")
    op.create_check_constraint("ck_questions_intent", "questions", "intent IN ('now', 'past', 'none')")


def downgrade() -> None:
    op.execute("DELETE FROM questions WHERE intent = 'none'")
    op.drop_constraint("ck_questions_intent", "questions", type_="check")
    op.create_check_constraint("ck_questions_intent", "questions", "intent IN ('now', 'past')")
    op.drop_column("answers", "client_latency")
    op.drop_column("questions", "stt")
