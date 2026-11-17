"""Image understanding: objects, OCR text, embeddings, frames.informative.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # OCR text or at least one detected object.
    op.add_column(
        "frames",
        sa.Column("informative", sa.Boolean, nullable=False, server_default=sa.text("false")),
    )

    # Every table below is deleted with its frame (ON DELETE CASCADE): retention removes all.
    op.create_table(
        "detected_objects",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("frame_id", UUID(as_uuid=True),
                  sa.ForeignKey("frames.id", ondelete="CASCADE"), nullable=False),
        sa.Column("label", sa.String(50), nullable=False),
        sa.Column("confidence", sa.Float, nullable=False),
        sa.Column("bbox", JSONB, nullable=False),  # {"x", "y", "w", "h"} in image pixels
    )
    op.create_index("ix_detected_objects_frame_id", "detected_objects", ["frame_id"])
    op.create_index("ix_detected_objects_label", "detected_objects", ["label"])

    op.create_table(
        "ocr_results",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("frame_id", UUID(as_uuid=True),
                  sa.ForeignKey("frames.id", ondelete="CASCADE"), nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("confidence", sa.Float, nullable=False),
        sa.Column("bbox", JSONB, nullable=False),
        sa.Column("language", sa.String(8)),
    )
    op.create_index("ix_ocr_results_frame_id", "ocr_results", ["frame_id"])
    # Fuzzy text search ("what was written on the door"): trigram index (pg_trgm, from 0001).
    op.create_index("ix_ocr_results_text_trgm", "ocr_results", ["text"],
                    postgresql_using="gin", postgresql_ops={"text": "gin_trgm_ops"})

    op.create_table(
        "frame_embeddings",
        sa.Column("frame_id", UUID(as_uuid=True),
                  sa.ForeignKey("frames.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("model", sa.String(60), nullable=False),
        # CLIP ViT-B/32, L2-normalised, computed from the stored (blurred) image only.
        sa.Column("embedding", Vector(512), nullable=False),
    )
    op.create_index("ix_frame_embeddings_hnsw", "frame_embeddings", ["embedding"],
                    postgresql_using="hnsw", postgresql_ops={"embedding": "vector_cosine_ops"})


def downgrade() -> None:
    op.drop_index("ix_frame_embeddings_hnsw", table_name="frame_embeddings")
    op.drop_table("frame_embeddings")
    op.drop_index("ix_ocr_results_text_trgm", table_name="ocr_results")
    op.drop_index("ix_ocr_results_frame_id", table_name="ocr_results")
    op.drop_table("ocr_results")
    op.drop_index("ix_detected_objects_label", table_name="detected_objects")
    op.drop_index("ix_detected_objects_frame_id", table_name="detected_objects")
    op.drop_table("detected_objects")
    op.drop_column("frames", "informative")
