"""YOLO-World labels on keyframes (0.13.0): which detector found each object.

- detected_objects.source: "yolo" (the pipeline's COCO model, every existing row) or "world"
  (YOLO-World on keyframes: door, stairs, paper, sign, pole)

Back to the 0.9.3 demo schema: `alembic downgrade 0008` (goes through 0009).

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "detected_objects",
        sa.Column("source", sa.String(10), nullable=False, server_default=sa.text("'yolo'")),
    )


def downgrade() -> None:
    # World labels are only useful with their source: remove them with the column.
    op.execute("DELETE FROM detected_objects WHERE source = 'world'")
    op.drop_column("detected_objects", "source")
