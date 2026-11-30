"""Keeper exception (0.10.0): the one enrolled keeper, their face embeddings, and which stored
frames show the keeper's face unblurred.

- keepers: name, consent time, exception on/off (off by default); at most one row
- keeper_embeddings: SFace vector(128), one per enrolment photo (photos are never stored)
- frames.keeper_visible / frames.keeper_boxes: deleting the keeper deletes those frames; a
  vision model gets the boxes blurred

Back to the 0.9.3 demo schema: `alembic downgrade 0008` (drops all of this).

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "keepers",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("exception_enabled", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ux_keepers_single", "keepers", [sa.text("(true)")], unique=True)
    op.create_table(
        "keeper_embeddings",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "keeper_id",
            UUID(as_uuid=True),
            sa.ForeignKey("keepers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("model", sa.String(60), nullable=False),
        sa.Column("embedding", Vector(128), nullable=False),
    )
    op.create_index("ix_keeper_embeddings_keeper_id", "keeper_embeddings", ["keeper_id"])
    op.add_column(
        "frames",
        sa.Column("keeper_visible", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    op.add_column("frames", sa.Column("keeper_boxes", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("frames", "keeper_boxes")
    op.drop_column("frames", "keeper_visible")
    op.drop_index("ix_keeper_embeddings_keeper_id", table_name="keeper_embeddings")
    op.drop_table("keeper_embeddings")
    op.drop_index("ux_keepers_single", table_name="keepers")
    op.drop_table("keepers")
