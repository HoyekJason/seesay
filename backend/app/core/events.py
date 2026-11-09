"""In-process events bus: modules publish small JSON events, WebSocket clients subscribe.

Publishing never blocks. Each subscriber has a bounded queue; when a slow client's queue is full
the oldest event is dropped, so one stuck dashboard tab cannot hold up streaming or other tabs.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

Event = dict[str, Any]


class EventBus:
    def __init__(self, queue_size: int = 200) -> None:
        self._queue_size = queue_size
        self._subscribers: set[asyncio.Queue[Event]] = set()

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def publish(self, type_: str, **data: Any) -> Event:
        event: Event = {"type": type_, "at": datetime.now(UTC).isoformat(), **data}
        for queue in self._subscribers:
            if queue.full():
                queue.get_nowait()  # drop the oldest event for this slow subscriber
            queue.put_nowait(event)
        return event

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[Event]]:
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)
