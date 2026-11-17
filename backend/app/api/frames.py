"""Stored keyframes (read-only: frames are stored by the server's own sampling, never uploaded).

GET  /api/frames              list, newest first (filters: session, time range; paged)
GET  /api/frames/{id}         detail, with the text read in the frame and its objects
GET  /api/frames/{id}/image   the stored (face-blurred) JPEG, streamed through the backend
GET  /api/frames/{id}/thumb   its thumbnail

Images are streamed through the backend instead of handing presigned S3 URLs to the browser:
the dashboard is served over HTTPS and SeaweedFS speaks plain HTTP (mixed content), and this
keeps the storage endpoint private. Expired frames are invisible everywhere (`expires_at`).
"""

import asyncio
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_storage
from app.database.models import Frame
from app.database.repositories import frames as frames_repo
from app.storage.s3 import ObjectNotFoundError, S3Storage

router = APIRouter(prefix="/api/frames", tags=["frames"])


class FrameOut(BaseModel):
    id: UUID
    session_id: UUID
    source: Literal["phone", "server"]  # "phone" only on rows from before version 0.4.0
    captured_at: datetime
    expires_at: datetime
    width: int
    height: int
    size_bytes: int
    blur_score: float
    brightness: float
    faces_blurred: int
    enhanced: bool
    informative: bool
    image_url: str
    thumb_url: str


class BoxOut(BaseModel):
    x: int
    y: int
    w: int
    h: int


class TextOut(BaseModel):
    text: str
    confidence: float
    language: str | None
    bbox: BoxOut


class ObjectOut(BaseModel):
    label: str
    confidence: float
    bbox: BoxOut


class FrameDetail(FrameOut):
    texts: list[TextOut]
    objects: list[ObjectOut]
    has_embedding: bool


class FrameList(BaseModel):
    items: list[FrameOut]
    total: int
    limit: int
    offset: int


def frame_out(frame: Frame) -> FrameOut:
    return FrameOut(
        id=frame.id,
        session_id=frame.session_id,
        source=frame.source,
        captured_at=frame.captured_at,
        expires_at=frame.expires_at,
        width=frame.width,
        height=frame.height,
        size_bytes=frame.size_bytes,
        blur_score=round(frame.blur_score, 1),
        brightness=round(frame.brightness, 1),
        faces_blurred=frame.faces_blurred,
        enhanced=frame.enhanced,
        informative=frame.informative,
        image_url=f"/api/frames/{frame.id}/image",
        thumb_url=f"/api/frames/{frame.id}/thumb",
    )


@router.get("", response_model=FrameList)
async def list_frames(
    db: Annotated[AsyncSession, Depends(get_db)],
    session_id: UUID | None = None,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FrameList:
    frames, total = await frames_repo.list_frames(
        db,
        now=datetime.now(UTC),
        session_id=session_id,
        start=start,
        end=end,
        limit=limit,
        offset=offset,
    )
    return FrameList(items=[frame_out(f) for f in frames], total=total, limit=limit, offset=offset)


async def visible_frame(frame_id: UUID, db: Annotated[AsyncSession, Depends(get_db)]) -> Frame:
    frame = await frames_repo.get_visible_frame(db, frame_id, datetime.now(UTC))
    if frame is None:  # unknown, deleted or expired: all look the same from outside
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Frame not found")
    return frame


@router.get("/{frame_id}", response_model=FrameDetail)
async def get_frame(
    frame: Annotated[Frame, Depends(visible_frame)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> FrameDetail:
    texts = await frames_repo.frame_texts(db, frame.id)
    objects = await frames_repo.frame_objects(db, frame.id)
    return FrameDetail(
        **frame_out(frame).model_dump(),
        texts=[
            TextOut(text=t.text, confidence=t.confidence, language=t.language, bbox=t.bbox)
            for t in texts
        ],
        objects=[ObjectOut(label=o.label, confidence=o.confidence, bbox=o.bbox) for o in objects],
        has_embedding=await frames_repo.has_embedding(db, frame.id),
    )


async def _stream(storage: S3Storage, key: str) -> StreamingResponse:
    try:
        chunks, size = await asyncio.to_thread(storage.open_stream, key)
    except ObjectNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Frame not found") from exc
    return StreamingResponse(
        chunks,  # sync iterator: Starlette reads it in a worker thread
        media_type="image/jpeg",
        # no-store: the browser must not keep a copy past the frame's retention time.
        headers={"Content-Length": str(size), "Cache-Control": "no-store"},
    )


@router.get("/{frame_id}/image")
async def frame_image(
    frame: Annotated[Frame, Depends(visible_frame)],
    storage: Annotated[S3Storage, Depends(get_storage)],
) -> StreamingResponse:
    return await _stream(storage, frame.object_key)


@router.get("/{frame_id}/thumb")
async def frame_thumb(
    frame: Annotated[Frame, Depends(visible_frame)],
    storage: Annotated[S3Storage, Depends(get_storage)],
) -> StreamingResponse:
    return await _stream(storage, frame.thumb_key)
