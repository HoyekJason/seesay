"""Number of requests sent to the quota-limited provider (Gemini) for each answer.

0 (no request), 1, or 2 when the one retry after a 503 was used. The daily and per-minute quota
counts sum this column. Existing answers with a recorded request count as 1.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "answers",
        sa.Column("provider_requests", sa.Integer, nullable=False, server_default=sa.text("0")),
    )
    op.execute("UPDATE answers SET provider_requests = 1 WHERE provider_requested_at IS NOT NULL")


def downgrade() -> None:
    op.drop_column("answers", "provider_requests")
