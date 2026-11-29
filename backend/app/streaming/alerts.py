"""SOS alerts (0.9.0): raised by the phone (`POST /api/sos`, its trigger comes in 0.9.2) or by
hand for a test, shown on every dashboard as a large red banner until someone clicks "Seen".

Kept in memory only (a restart clears them). Each alert names the newest stored frame at the
moment it was raised — a stored frame is already face-blurred, so the banner can show it; the
live picture is never recorded for an alert.

Events: `sos.raised` {id, raised_at, session_id, frame_id, frame_age_s}, `sos.seen` {id, seen_at}.
"""

import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.core.events import EventBus


@dataclass(slots=True)
class Alert:
    id: str
    raised_at: datetime
    session_id: str | None
    frame_id: str | None
    frame_age_s: float | None
    seen_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["raised_at"] = self.raised_at.isoformat()
        data["seen_at"] = self.seen_at.isoformat() if self.seen_at else None
        return data


class AlertBook:
    MAX_KEPT = 50

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._alerts: dict[str, Alert] = {}

    def raise_alert(
        self,
        session_id: UUID | None,
        frame_id: UUID | None,
        frame_captured_at: datetime | None,
        now: datetime | None = None,
    ) -> Alert:
        now = now or datetime.now(UTC)
        alert = Alert(
            id=uuid.uuid4().hex,
            raised_at=now,
            session_id=str(session_id) if session_id else None,
            frame_id=str(frame_id) if frame_id else None,
            frame_age_s=(
                round((now - frame_captured_at).total_seconds(), 1) if frame_captured_at else None
            ),
        )
        self._alerts[alert.id] = alert
        while len(self._alerts) > self.MAX_KEPT:  # oldest first (dicts keep insertion order)
            self._alerts.pop(next(iter(self._alerts)))
        self._bus.publish("sos.raised", **alert.as_dict())
        return alert

    def seen(self, alert_id: str, now: datetime | None = None) -> Alert | None:
        alert = self._alerts.get(alert_id)
        if alert is None:
            return None
        if alert.seen_at is None:
            alert.seen_at = now or datetime.now(UTC)
            self._bus.publish("sos.seen", id=alert.id, seen_at=alert.seen_at.isoformat())
        return alert

    def active(self) -> list[Alert]:
        """Alerts nobody has marked as seen, newest first."""
        return sorted(
            (a for a in self._alerts.values() if a.seen_at is None),
            key=lambda a: a.raised_at,
            reverse=True,
        )
