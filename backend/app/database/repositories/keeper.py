"""The one enrolled keeper (0.10.0): name, consent, exception switch and face embeddings."""

import uuid
from datetime import datetime

import numpy as np
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Keeper as KeeperRow
from app.database.models import KeeperEmbedding


class KeeperExistsError(RuntimeError):
    """A keeper is already enrolled: delete it first."""


async def load(db: AsyncSession) -> tuple[KeeperRow, np.ndarray] | None:
    """The keeper and its embeddings (N x 128, float32), or None."""
    row = await db.scalar(select(KeeperRow).limit(1))
    if row is None:
        return None
    vectors = list(
        await db.scalars(
            select(KeeperEmbedding.embedding)
            .where(KeeperEmbedding.keeper_id == row.id)
            .order_by(KeeperEmbedding.id)
        )
    )
    return row, np.array([np.asarray(v, np.float32) for v in vectors], np.float32)


async def create(
    db: AsyncSession,
    name: str,
    consent_at: datetime,
    embeddings: np.ndarray,
    model: str,
) -> KeeperRow:
    if await db.scalar(select(KeeperRow.id).limit(1)) is not None:
        raise KeeperExistsError("a keeper is already enrolled")
    row = KeeperRow(id=uuid.uuid4(), name=name, consent_at=consent_at, exception_enabled=False)
    db.add(row)
    await db.flush()
    db.add_all(
        KeeperEmbedding(keeper_id=row.id, model=model, embedding=vector.tolist())
        for vector in embeddings
    )
    return row


async def set_exception(db: AsyncSession, enabled: bool) -> bool:
    """Switch the exception on or off. False when no keeper is enrolled."""
    result = await db.execute(update(KeeperRow).values(exception_enabled=enabled))
    return bool(result.rowcount)


async def delete_all(db: AsyncSession) -> bool:
    """Remove the keeper and (cascade) every embedding. False when there was none."""
    result = await db.execute(delete(KeeperRow))
    return bool(result.rowcount)
