"""Retention job (CLAUDE.md rule 4: keep only what is needed).

Every RETENTION_INTERVAL_S (60 s):  mark expired frames `deleted`  ->  delete their objects
(image + thumbnail) from SeaweedFS  ->  delete the rows.

Idempotent and safe to re-run: a crash between two steps leaves rows in `deleted`, which the
next run picks up again; deleting an object that is already gone is not an error. Frames are
hidden from the API as soon as `expires_at` passes, even before this job runs.
"""

import asyncio
import contextlib
import logging
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.events import EventBus
from app.database.repositories import frames as frames_repo

logger = logging.getLogger(__name__)

BATCH = 200


class ObjectDeleter(Protocol):
    def delete_keys(self, keys: list[str]) -> None: ...


async def run_retention_once(
    session_factory: async_sessionmaker,
    storage: ObjectDeleter,
    bus: EventBus | None = None,
    now: datetime | None = None,
) -> int:
    """Delete everything that has expired. Returns the number of frames removed."""
    now = now or datetime.now(UTC)
    async with session_factory() as db, db.begin():
        await frames_repo.mark_expired(db, now)

    removed = 0
    while True:
        async with session_factory() as db, db.begin():
            batch = await frames_repo.deleted_frames(db, BATCH)
            if not batch:
                break
            keys = [key for frame in batch for key in (frame.object_key, frame.thumb_key)]
            # Objects first: if this raises, the rows stay `deleted` and are retried next run.
            await asyncio.to_thread(storage.delete_keys, keys)
            ids = [frame.id for frame in batch]
            await frames_repo.delete_frame_rows(db, ids)
        removed += len(ids)
        if bus is not None:
            bus.publish("frames.expired", frame_ids=[str(i) for i in ids])
    if removed:
        logger.info("retention: removed %d expired frames", removed)
    return removed


class RetentionJob:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        storage: ObjectDeleter,
        bus: EventBus,
        interval_s: float,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._bus = bus
        self._interval_s = interval_s
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="retention")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self._interval_s)
            try:
                await run_retention_once(self._session_factory, self._storage, self._bus)
            except Exception:  # database or storage down: log and try again next interval
                logger.exception("retention run failed; will retry")
