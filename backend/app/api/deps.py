"""Shared FastAPI dependencies (each one is overridable in tests)."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import EventBus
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


def get_storage(request: Request) -> S3Storage:
    return request.app.state.storage
