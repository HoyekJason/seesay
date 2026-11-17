"""Gemini free-tier quota, checked BEFORE a request is sent (no request is spent on a 429).

- per minute: GEMINI_RATE_PER_MINUTE requests sent in the last 60 s;
- per day: GEMINI_DAILY_LIMIT requests since midnight Pacific time — Google's quota day.

Counts come from the database (`answers.provider_requested_at`), so a restart does not reset
them, plus the requests in flight whose answer is not written yet. Failed requests and 429s
count too: they may count against Google's quota as well.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Literal

Refusal = Literal["rate_limited", "daily_limit"]
CountSince = Callable[[datetime], Awaitable[int]]

PACIFIC_STANDARD = timedelta(hours=-8)
PACIFIC_DAYLIGHT = timedelta(hours=-7)


def _nth_sunday(year: int, month: int, n: int) -> datetime:
    first = datetime(year, month, 1, tzinfo=UTC)
    offset = (6 - first.weekday()) % 7  # Monday=0 ... Sunday=6
    return first + timedelta(days=offset + 7 * (n - 1))


def pacific_offset(moment: datetime) -> timedelta:
    """UTC offset of US Pacific time at `moment` (DST from the second Sunday of March, 2:00
    local, to the first Sunday of November, 2:00 local). Written out to avoid needing the
    tz database (`tzdata`) on Windows."""
    moment = moment.astimezone(UTC)
    year = moment.year
    dst_start = _nth_sunday(year, 3, 2) + timedelta(hours=10)  # 02:00 PST = 10:00 UTC
    dst_end = _nth_sunday(year, 11, 1) + timedelta(hours=9)  # 02:00 PDT = 09:00 UTC
    return PACIFIC_DAYLIGHT if dst_start <= moment < dst_end else PACIFIC_STANDARD


def pacific_day_start(now: datetime) -> datetime:
    """The last midnight in US Pacific time, as a UTC datetime."""
    now = now.astimezone(UTC)
    local = now + pacific_offset(now)
    midnight_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight_local - pacific_offset(now)
    # the offset at midnight can differ from the offset now (DST changes at 02:00 local)
    return midnight_local - pacific_offset(start)


class GeminiQuota:
    def __init__(self, per_minute: int, per_day: int, count_since: CountSince) -> None:
        self.per_minute = per_minute
        self.per_day = per_day
        self._count_since = count_since
        self._pending = 0  # reserved, answer not written yet
        self._lock = asyncio.Lock()

    async def requests_today(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        return await self._count_since(pacific_day_start(now)) + self._pending

    async def reserve(self, now: datetime | None = None) -> Refusal | None:
        """None: one request may be sent now (call `release` once its answer is stored).
        Otherwise why it must not be sent."""
        now = now or datetime.now(UTC)
        async with self._lock:
            if await self._count_since(pacific_day_start(now)) + self._pending >= self.per_day:
                return "daily_limit"
            if await self._count_since(now - timedelta(seconds=60)) + self._pending >= (
                self.per_minute
            ):
                return "rate_limited"
            self._pending += 1
            return None

    def release(self) -> None:
        self._pending = max(0, self._pending - 1)
