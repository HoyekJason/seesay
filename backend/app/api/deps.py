"""Shared FastAPI dependencies (each one is overridable in tests)."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import EventBus
from app.database.repositories import sessions as sessions_repo
from app.processing.pipeline import FramePipeline
from app.storage.s3 import S3Storage
from app.streaming.manager import StreamManager


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """One DB session per request; commits on success, rolls back on error."""
    async with request.app.state.session_factory() as db:
        try:
            yield db
            await db.commit()
        except BaseException:
            await db.rollback()
            raise


def get_streams(request: Request) -> StreamManager:
    return request.app.state.streams


def get_bus(request: Request) -> EventBus:
    return request.app.state.bus


def get_pipeline(request: Request) -> FramePipeline:
    return request.app.state.pipeline


def get_storage(request: Request) -> S3Storage:
    return request.app.state.storage


SessionLookup = Callable[[UUID], Awaitable[bool]]


def get_session_lookup(db: Annotated[AsyncSession, Depends(get_db)]) -> SessionLookup:
    """Returns `exists(session_id)`; tests override this to run without a database."""

    async def exists(session_id: UUID) -> bool:
        return await sessions_repo.session_exists(db, session_id)

    return exists
