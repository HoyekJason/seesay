"""Devices and streaming sessions."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Device, Session


async def start_session(
    db: AsyncSession,
    *,
    strategy: str,
    device_id: UUID | None = None,
    label: str | None = None,
    user_agent: str | None = None,
) -> Session:
    """Create a session for a device (reused if known, created otherwise).

    The device's previous active sessions are marked ended: each Start on the phone opens a new
    session, and automatic reconnects reuse the current one instead of calling this.
    """
    now = datetime.now(UTC)
    device = await db.get(Device, device_id) if device_id else None
    if device is None:
        device = Device(label=label, user_agent=user_agent, last_seen_at=now)
        db.add(device)
        await db.flush()
    else:
        device.last_seen_at = now
        if user_agent:
            device.user_agent = user_agent
        if label:
            device.label = label
        await db.execute(
            update(Session)
            .where(Session.device_id == device.id, Session.status == "active")
            .values(status="ended", ended_at=now)
        )

    session = Session(device_id=device.id, strategy=strategy, status="active")
    db.add(session)
    await db.flush()
    await db.refresh(session)
    return session


async def session_exists(db: AsyncSession, session_id: UUID) -> bool:
    return (await db.scalar(select(Session.id).where(Session.id == session_id))) is not None
