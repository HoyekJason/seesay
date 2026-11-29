"""Questions may have the intent "repeat": the last answer is said again (0.8.1).

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_questions_intent", "questions", type_="check")
    op.create_check_constraint(
        "ck_questions_intent", "questions", "intent IN ('now', 'past', 'repeat', 'none')"
    )


def downgrade() -> None:
    op.execute("UPDATE questions SET intent = 'now' WHERE intent = 'repeat'")
    op.drop_constraint("ck_questions_intent", "questions", type_="check")
    op.create_check_constraint(
        "ck_questions_intent", "questions", "intent IN ('now', 'past', 'none')"
    )
