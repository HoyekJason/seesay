import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.assistant.quota import GeminiQuota, pacific_day_start


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@pytest.mark.parametrize(
    ("now", "start"),
    [
        ("2026-11-17T12:00:00", "2026-11-17T08:00:00"),  # winter: midnight PST = 08:00 UTC
        ("2026-11-17T07:59:00", "2026-11-16T08:00:00"),  # still the previous Pacific day
        ("2026-07-01T07:01:00", "2026-07-01T07:00:00"),  # summer: midnight PDT = 07:00 UTC
        ("2026-07-01T06:59:00", "2026-06-30T07:00:00"),
        ("2026-03-08T09:00:00", "2026-03-08T08:00:00"),  # DST starts later that night
        ("2026-11-01T08:30:00", "2026-11-01T07:00:00"),  # DST ends later that night
        ("2026-11-02T08:30:00", "2026-11-02T08:00:00"),
    ],
)
def test_quota_day_is_midnight_to_midnight_pacific(now: str, start: str) -> None:
    assert pacific_day_start(utc(now)) == utc(start)


class Counter:
    """Fake database: the times at which requests were recorded as sent."""

    def __init__(self) -> None:
        self.sent: list[datetime] = []

    async def __call__(self, since: datetime) -> int:
        return sum(t >= since for t in self.sent)


def test_refused_at_the_per_minute_limit_before_any_request() -> None:
    async def scenario() -> None:
        db, now = Counter(), utc("2026-11-17T12:00:00")
        quota = GeminiQuota(per_minute=2, per_day=500, count_since=db)
        for _ in range(2):
            assert await quota.reserve(now) is None
            db.sent.append(now)
            quota.release()
        assert await quota.reserve(now) == "rate_limited"
        assert await quota.reserve(now + timedelta(seconds=61)) is None  # a minute later

    asyncio.run(scenario())


def test_refused_at_the_daily_limit_until_the_next_pacific_day() -> None:
    async def scenario() -> None:
        db, now = Counter(), utc("2026-11-17T12:00:00")
        db.sent = [now - timedelta(hours=3, seconds=i) for i in range(5)]
        quota = GeminiQuota(per_minute=15, per_day=5, count_since=db)
        assert await quota.requests_today(now) == 5
        assert await quota.reserve(now) == "daily_limit"
        assert await quota.reserve(utc("2026-11-18T08:00:01")) is None  # new Pacific day

    asyncio.run(scenario())


def test_requests_in_flight_count_until_released() -> None:
    async def scenario() -> None:
        db, now = Counter(), utc("2026-11-17T12:00:00")
        quota = GeminiQuota(per_minute=1, per_day=500, count_since=db)
        assert await quota.reserve(now) is None  # sent, answer not stored yet
        assert await quota.requests_today(now) == 1
        assert await quota.reserve(now) == "rate_limited"
        db.sent.append(now)
        quota.release()
        assert await quota.requests_today(now) == 1

    asyncio.run(scenario())
