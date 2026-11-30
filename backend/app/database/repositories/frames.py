"""Frames and pipeline events."""

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Integer, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models import DetectedObject, Frame, FrameEmbedding, OcrResult, PipelineEvent
from app.processing.faces import Box, Detection
from app.processing.ocr import TextBox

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
    enhanced: bool = False
    informative: bool = False
    # Keeper exception (0.10.0): the enrolled keeper's face is unblurred in the stored image,
    # in these (padded) boxes [x, y, w, h]. Blurred again before any vision model sees it.
    keeper_visible: bool = False
    keeper_boxes: list[list[int]] | None = None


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


def _bbox(box: Box) -> dict[str, int]:
    return {"x": box.x, "y": box.y, "w": box.w, "h": box.h}


class DbFrameSink:
    """Database side of the pipeline: a stored frame with its objects and timing events
    (`FrameSink`), and later the enrichment results for it (`EnrichmentSink`)."""

    def __init__(self, session_factory: async_sessionmaker) -> None:
        self._session_factory = session_factory

    async def save(
        self,
        frame: NewFrame | None,
        events: list[NewEvent],
        objects: Sequence[Detection] = (),
    ) -> None:
        async with self._session_factory() as db, db.begin():
            if frame is not None:
                db.add(Frame(**asdict(frame)))
                await db.flush()  # the events and objects reference the frame
                db.add_all(
                    DetectedObject(
                        frame_id=frame.id,
                        label=found.label,
                        confidence=round(found.confidence, 3),
                        bbox=_bbox(found.box),
                    )
                    for found in objects
                )
            db.add_all(PipelineEvent(**asdict(event)) for event in events)

    async def save_world(
        self, frame_id: UUID, detections: Sequence[Detection], events: list[NewEvent]
    ) -> bool:
        """YOLO-World labels for a stored keyframe (0.13.0), `source = 'world'`. Returns False,
        writing only the events (without a frame reference), when the frame is already gone."""
        async with self._session_factory() as db, db.begin():
            exists = await db.scalar(
                select(Frame.id).where(Frame.id == frame_id, Frame.status == "active")
            )
            if exists is not None:
                db.add_all(
                    DetectedObject(
                        frame_id=frame_id,
                        label=found.label,
                        confidence=round(found.confidence, 3),
                        bbox=_bbox(found.box),
                        source="world",
                    )
                    for found in detections
                )
            for event in events:
                data = asdict(event)
                if exists is None:
                    data["frame_id"] = None
                db.add(PipelineEvent(**data))
        return exists is not None

    async def save_enrichment(
        self,
        frame_id: UUID,
        *,
        texts: Sequence[TextBox],
        embedding: list[float] | None,
        embedding_model: str | None,
        informative: bool | None,
        events: list[NewEvent],
    ) -> bool:
        """Write OCR text, the embedding and `informative` for a stored frame. Returns False,
        writing only the events (without a frame reference), when the frame is already gone."""
        async with self._session_factory() as db, db.begin():
            exists = await db.scalar(select(Frame.id).where(Frame.id == frame_id)) is not None
            if exists:
                db.add_all(
                    OcrResult(
                        frame_id=frame_id,
                        text=line.text,
                        confidence=line.confidence,
                        bbox=_bbox(line.box),
                        language=line.language,
                    )
                    for line in texts
                )
                if embedding is not None and embedding_model is not None:
                    await db.merge(
                        FrameEmbedding(
                            frame_id=frame_id, model=embedding_model, embedding=embedding
                        )
                    )
                if informative is not None:
                    await db.execute(
                        update(Frame).where(Frame.id == frame_id).values(informative=informative)
                    )
            for event in events:
                values = asdict(event)
                if not exists:
                    values["frame_id"] = None
                db.add(PipelineEvent(**values))
        return exists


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


async def frames_by_ids(db: AsyncSession, ids: list[UUID]) -> dict[UUID, Frame]:
    if not ids:
        return {}
    return {f.id: f for f in await db.scalars(select(Frame).where(Frame.id.in_(ids)))}


async def get_visible_frame(db: AsyncSession, frame_id: UUID, now: datetime) -> Frame | None:
    return await db.scalar(select(Frame).where(Frame.id == frame_id, _visible(now)))


async def frame_objects(db: AsyncSession, frame_id: UUID) -> list[DetectedObject]:
    rows = await db.scalars(
        select(DetectedObject)
        .where(DetectedObject.frame_id == frame_id)
        .order_by(DetectedObject.confidence.desc(), DetectedObject.id)
    )
    return list(rows)


async def frame_texts(db: AsyncSession, frame_id: UUID) -> list[OcrResult]:
    rows = await db.scalars(
        select(OcrResult).where(OcrResult.frame_id == frame_id).order_by(OcrResult.id)
    )
    return list(rows)


async def has_embedding(db: AsyncSession, frame_id: UUID) -> bool:
    found = await db.scalar(
        select(FrameEmbedding.frame_id).where(FrameEmbedding.frame_id == frame_id)
    )
    return found is not None


# --- retention (rule 4): mark deleted -> delete S3 objects -> delete rows ---


async def mark_expired(db: AsyncSession, now: datetime) -> int:
    result = await db.execute(
        update(Frame)
        .where(Frame.status == "active", Frame.expires_at <= now)
        .values(status="deleted")
    )
    return result.rowcount or 0


async def mark_keeper_frames_deleted(db: AsyncSession) -> int:
    """Deleting the keeper (0.10.0) deletes every stored frame that shows their face
    unblurred: marked here, removed by `run_retention_once` (objects, then rows)."""
    result = await db.execute(
        update(Frame)
        .where(Frame.status == "active", Frame.keeper_visible.is_(True))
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


async def regions_blurred_since(session_factory: async_sessionmaker, since: datetime) -> int:
    """Face and head-area regions blurred by the pipeline since `since`: each "blur" step's
    regions plus the regions the re-check added. From `pipeline_events`, which survive
    retention, so the count covers frames already deleted."""
    regions = func.coalesce(PipelineEvent.detail["regions"].astext.cast(Integer), 0)
    added = func.coalesce(PipelineEvent.detail["regions_added"].astext.cast(Integer), 0)
    async with session_factory() as db:
        total = await db.scalar(
            select(func.coalesce(func.sum(regions + added), 0)).where(
                PipelineEvent.created_at >= since, PipelineEvent.step.in_(("blur", "recheck"))
            )
        )
    return int(total or 0)
