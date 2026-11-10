"""Bounded analysis queue: CPU-heavy frame processing runs here, never on the event loop.

A small thread pool (ANALYSIS_WORKERS, default 1) so the live stream keeps its cores. Work
that would exceed ANALYSIS_QUEUE_SIZE pending jobs (running + waiting) is refused immediately
with `QueueFullError` — the API answers 503 and the phone simply skips that keyframe, instead
of a backlog of stale frames building up.
"""

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

T = TypeVar("T")


class QueueFullError(RuntimeError):
    """Too many frames are already waiting for analysis."""


class AnalysisQueue:
    def __init__(self, workers: int, max_pending: int) -> None:
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="analysis")
        self._max_pending = max_pending
        self._pending = 0  # only touched on the event loop

    @property
    def depth(self) -> int:
        return self._pending

    async def run(self, fn: Callable[..., T], *args: object) -> T:
        if self._pending >= self._max_pending:
            raise QueueFullError(f"{self._pending} frames pending")
        self._pending += 1
        try:
            return await asyncio.get_running_loop().run_in_executor(self._executor, fn, *args)
        finally:
            self._pending -= 1

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
