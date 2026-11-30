"""The phone's settings and SOS alerts for the dashboard (0.9.0).

GET  /api/phone/settings       what the phone reported last, and whether it is connected
PUT  /api/phone/settings       {"changes": {...}} -> sent to the phone, which applies them at
                               once and confirms; answers with the settings it now uses.
                               Like every endpoint: needs the token only when API_TOKEN is
                               set (on a trusted LAN it is open, decided by Jason Nov 29).
POST /api/sos                  raise an SOS alert (the phone's trigger comes in 0.9.2)
GET  /api/sos                  alerts not seen yet, newest first
POST /api/sos/{id}/seen        mark an alert as seen (every dashboard hides it)
"""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.assistant.service import SessionNotFoundError
from app.core.config import Settings, get_settings
from app.database.repositories import questions as questions_repo
from app.streaming.alerts import AlertBook
from app.streaming.phone_settings import (
    PhoneDidNotConfirmError,
    PhoneNotConnectedError,
    PhoneRefusedError,
    PhoneSettingsHub,
)

router = APIRouter(tags=["phone"])


class PhoneSettingsChanges(BaseModel):
    """The settings the dashboard may change, with the phone's own choices and ranges."""

    model_config = ConfigDict(extra="forbid")

    questionLanguage: Literal["auto", "en", "fr", "ar"] | None = None
    pictureSize: str | None = Field(default=None, max_length=32)
    quality: float | None = Field(default=None, ge=0.1, le=1.0)
    silenceMs: Literal[1000, 1500, 2000, 3000] | None = None
    micLevel: Literal["quiet", "normal", "noisy"] | None = None
    maxQuestionMs: Literal[10_000, 15_000, 20_000, 30_000] | None = None
    voiceEnabled: bool | None = None
    speechRate: float | None = Field(default=None, ge=0.5, le=2.0)
    speechVolume: float | None = Field(default=None, ge=0.0, le=1.0)
    obstacleWarnings: bool | None = None  # 0.11.0
    arabicStyle: Literal["standard", "lebanese"] | None = None  # 0.13.2


class SettingsRequest(BaseModel):
    changes: PhoneSettingsChanges


class PhoneSettingsOut(BaseModel):
    connected: bool
    settings: dict[str, Any] | None
    reported_at: datetime | None


class SosRequest(BaseModel):
    session_id: UUID | None = None


def _hub(request: Request) -> PhoneSettingsHub:
    return request.app.state.phone


def _alerts(request: Request) -> AlertBook:
    return request.app.state.alerts


@router.get("/api/obstacles/recent")
async def recent_obstacles(request: Request) -> dict[str, Any]:
    """The last 10 obstacle warnings (0.11.0, memory only), newest first."""
    return {"items": list(request.app.state.streams.obstacles.recent)}


@router.get("/api/phone/settings", response_model=PhoneSettingsOut)
async def get_phone_settings(hub: Annotated[PhoneSettingsHub, Depends(_hub)]) -> PhoneSettingsOut:
    return PhoneSettingsOut(
        connected=hub.connected, settings=hub.settings, reported_at=hub.reported_at
    )


@router.put("/api/phone/settings", response_model=PhoneSettingsOut)
async def put_phone_settings(
    body: SettingsRequest,
    hub: Annotated[PhoneSettingsHub, Depends(_hub)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> PhoneSettingsOut:
    # The token middleware already refused a request without the token when one is set.
    changes = body.changes.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(422, "No change given")
    try:
        await hub.request(changes)
    except PhoneNotConnectedError as exc:
        raise HTTPException(409, "No phone is connected") from exc
    except PhoneDidNotConfirmError as exc:
        raise HTTPException(504, "The phone did not confirm the change") from exc
    except PhoneRefusedError as exc:
        raise HTTPException(422, f"The phone refused the change: {exc}") from exc
    return PhoneSettingsOut(
        connected=hub.connected, settings=hub.settings, reported_at=hub.reported_at
    )


@router.post("/api/sos", status_code=201)
async def raise_sos(
    request: Request, body: SosRequest, alerts: Annotated[AlertBook, Depends(_alerts)]
) -> dict[str, Any]:
    now = datetime.now(UTC)
    async with request.app.state.session_factory() as db:
        if body.session_id is not None and not await questions_repo.session_exists(
            db, body.session_id
        ):
            raise HTTPException(404, str(SessionNotFoundError(str(body.session_id))))
        newest = await questions_repo.newest_visible_frame(db, now)
    alert = alerts.raise_alert(
        body.session_id,
        newest.id if newest else None,
        newest.captured_at if newest else None,
        now,
    )
    return alert.as_dict()


@router.get("/api/sos")
async def active_sos(alerts: Annotated[AlertBook, Depends(_alerts)]) -> dict[str, Any]:
    return {"items": [a.as_dict() for a in alerts.active()]}


@router.post("/api/sos/{alert_id}/seen")
async def sos_seen(alert_id: str, alerts: Annotated[AlertBook, Depends(_alerts)]) -> dict[str, Any]:
    alert = alerts.seen(alert_id)
    if alert is None:
        raise HTTPException(404, "Unknown alert")
    return alert.as_dict()
