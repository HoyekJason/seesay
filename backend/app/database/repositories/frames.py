"""Frames and pipeline events."""

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models import Frame, PipelineEvent

SERVER_ONLY = "server_only"


@dataclass(frozen=True, slots=True)
class NewFrame:
    id: UUID
    session_id: UUID
    source: str
    captured_at: datetime
    bucket: str
    object_key: str
    thumb_key: str
    width: int
    height: int
    size_bytes: int
    blur_score: float
    brightness: float
    phash: str
    faces_blurred: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class NewEvent:
    session_id: UUID
    step: str
    kept: bool
    frame_id: UUID | None = None
    bytes: int | None = None
    duration_ms: float | None = None
    detail: dict[str, Any] | None = None
    # Column kept from the time several strategies existed; all processing is on the server now.
    strategy: str = SERVER_ONLY


class DbFrameSink:
    """Writes a processed frame and its timing events in one transaction (pipeline `FrameSink`)."""

    def __init__(self, session_factory: async_sessionmaker) -> None:
        self._session_factory = session_factory

    async def save(self, frame: NewFrame | None, events: list[NewEvent]) -> None:
        async with self._session_factory() as db, db.begin():
            if frame is not None:
                db.add(Frame(**asdict(frame)))
                await db.flush()  # the events reference the frame
            db.add_all(PipelineEvent(**asdict(event)) for event in events)


def _visible(now: datetime):
    """A frame is visible while it is active AND not yet expired — even if the retention job
    has not run since it expired."""
    return (Frame.status == "active") & (Frame.expires_at > now)


async def list_frames(
    db: AsyncSession,
    *,
    now: datetime,
    session_id: UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Frame], int]:
    """Visible frames, newest first, plus the total matching count."""
    where = [_visible(now)]
    if session_id is not None:
        where.append(Frame.session_id == session_id)
    if start is not None:
        where.append(Frame.captured_at >= start)
    if end is not None:
        where.append(Frame.captured_at <= end)
    total = await db.scalar(select(func.count()).select_from(Frame).where(*where)) or 0
    rows = await db.scalars(
        select(Frame)
        .where(*where)
        .order_by(Frame.captured_at.desc(), Frame.id)
        .limit(limit)
        .offset(offset)
    )
    return list(rows), total


async def get_visible_frame(db: AsyncSession, frame_id: UUID, now: datetime) -> Frame | None:
    return await db.scalar(select(Frame).where(Frame.id == frame_id, _visible(now)))


# --- retention (rule 4): mark deleted -> delete S3 objects -> delete rows ---


async def mark_expired(db: AsyncSession, now: datetime) -> int:
    result = await db.execute(
        update(Frame)
        .where(Frame.status == "active", Frame.expires_at <= now)
        .values(status="deleted")
    )
    return result.rowcount or 0


async def deleted_frames(db: AsyncSession, limit: int) -> list[Frame]:
    rows = await db.scalars(
        select(Frame).where(Frame.status == "deleted").order_by(Frame.expires_at).limit(limit)
    )
    return list(rows)


async def delete_frame_rows(db: AsyncSession, frame_ids: list[UUID]) -> None:
    await db.execute(delete(Frame).where(Frame.id.in_(frame_ids)))
