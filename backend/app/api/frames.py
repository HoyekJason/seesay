"""Keyframes.

POST /api/frames              phone upload: multipart `image` (JPEG) + `metadata` (JSON)
GET  /api/frames              list, newest first (filters: session, time range; paged)
GET  /api/frames/{id}         detail
GET  /api/frames/{id}/image   the stored (face-blurred) JPEG, streamed through the backend
GET  /api/frames/{id}/thumb   its thumbnail

Images are streamed through the backend instead of handing presigned S3 URLs to the browser:
the dashboard is served over HTTPS and SeaweedFS speaks plain HTTP (mixed content), and this
keeps the storage endpoint private. Expired frames are invisible everywhere (`expires_at`).
"""

import asyncio
import json
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import SessionLookup, get_db, get_pipeline, get_session_lookup, get_storage
from app.core.config import Settings, get_settings
from app.database.models import Frame
from app.database.repositories import frames as frames_repo
from app.processing.pipeline import FrameInput, FramePipeline
from app.storage.s3 import ObjectNotFoundError, S3Storage
from app.workers.analysis import QueueFullError

router = APIRouter(prefix="/api/frames", tags=["frames"])

JPEG_MAGIC = b"\xff\xd8\xff"
MAX_METADATA_CHARS = 4000


class PhoneCounters(BaseModel):
    """What the phone's filter did since its previous upload (for the strategy comparison)."""

    checked: int = Field(default=0, ge=0)
    rejected_blur: int = Field(default=0, ge=0)
    rejected_brightness: int = Field(default=0, ge=0)
    rejected_duplicate: int = Field(default=0, ge=0)
    rejected_interval: int = Field(default=0, ge=0)
    upload_failed: int = Field(default=0, ge=0)


class FrameMetadata(BaseModel):
    session_id: UUID
    captured_at: datetime
    # Phone-side measurements; the server recomputes its own before storing.
    blur_score: float | None = Field(default=None, ge=0)
    brightness: float | None = Field(default=None, ge=0, le=255)
    phash: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    filter_ms: float | None = Field(default=None, ge=0)
    counters: PhoneCounters | None = None


class FrameOut(BaseModel):
    id: UUID
    session_id: UUID
    source: Literal["phone", "server"]
    captured_at: datetime
    expires_at: datetime
    width: int
    height: int
    size_bytes: int
    blur_score: float
    brightness: float
    faces_blurred: int
    image_url: str
    thumb_url: str


class FrameList(BaseModel):
    items: list[FrameOut]
    total: int
    limit: int
    offset: int


class UploadResult(BaseModel):
    stored: bool
    reason: str | None = None  # why the server rejected the frame
    frame: FrameOut | None = None


def _frame_out(frame) -> FrameOut:  # ORM Frame or pipeline StoredFrame (same field names)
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
        image_url=f"/api/frames/{frame.id}/image",
        thumb_url=f"/api/frames/{frame.id}/thumb",
    )


@router.post("", response_model=UploadResult)
async def upload_frame(
    request: Request,
    image: UploadFile,
    metadata: Annotated[str, Form(max_length=MAX_METADATA_CHARS)],
    pipeline: Annotated[FramePipeline, Depends(get_pipeline)],
    session_exists: Annotated[SessionLookup, Depends(get_session_lookup)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> UploadResult:
    """Returns 200 with `stored: true|false` (a rejected frame is a normal outcome, with its
    reason). 404 unknown session, 413 too large, 415 not a JPEG, 422 bad metadata, 503 busy."""
    max_bytes = settings.frame_max_upload_bytes
    if image.content_type != "image/jpeg":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only image/jpeg is accepted")
    if image.size is not None and image.size > max_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Image larger than 2 MB")
    data = await image.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Image larger than 2 MB")
    if not data.startswith(JPEG_MAGIC):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only image/jpeg is accepted")

    try:
        meta = FrameMetadata.model_validate(json.loads(metadata))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid metadata") from exc
    if not await session_exists(meta.session_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown session")

    now = datetime.now(UTC)
    captured_at = meta.captured_at if meta.captured_at.tzinfo else now
    captured_at = min(captured_at, now)  # a phone clock running ahead cannot post-date a frame
    try:
        result = await pipeline.ingest(
            FrameInput(
                session_id=meta.session_id,
                strategy=settings.strategy,
                source="phone",
                captured_at=captured_at,
                jpeg=data,
                client=meta.model_dump(
                    mode="json", exclude={"session_id", "captured_at"}, exclude_none=True
                ),
            )
        )
    except QueueFullError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Analysis queue is full; skip this frame",
            headers={"Retry-After": "1"},
        ) from exc
    return UploadResult(
        stored=result.stored,
        reason=result.reason,
        frame=_frame_out(result.frame) if result.frame else None,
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
    return FrameList(items=[_frame_out(f) for f in frames], total=total, limit=limit, offset=offset)


async def _visible_frame(frame_id: UUID, db: Annotated[AsyncSession, Depends(get_db)]) -> Frame:
    frame = await frames_repo.get_visible_frame(db, frame_id, datetime.now(UTC))
    if frame is None:  # unknown, deleted or expired: all look the same from outside
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Frame not found")
    return frame


@router.get("/{frame_id}", response_model=FrameOut)
async def get_frame(frame: Annotated[Frame, Depends(_visible_frame)]) -> FrameOut:
    return _frame_out(frame)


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
    frame: Annotated[Frame, Depends(_visible_frame)],
    storage: Annotated[S3Storage, Depends(get_storage)],
) -> StreamingResponse:
    return await _stream(storage, frame.object_key)


@router.get("/{frame_id}/thumb")
async def frame_thumb(
    frame: Annotated[Frame, Depends(_visible_frame)],
    storage: Annotated[S3Storage, Depends(get_storage)],
) -> StreamingResponse:
    return await _stream(storage, frame.thumb_key)
