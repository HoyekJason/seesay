"""POST /api/sessions — start a streaming session."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.core.config import Settings, Strategy, get_settings
from app.database.repositories import sessions as sessions_repo

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


class SessionCreate(BaseModel):
    device_id: UUID | None = Field(default=None, description="Known device; omit on first use")
    label: str | None = Field(default=None, max_length=100)


class SessionOut(BaseModel):
    id: UUID
    device_id: UUID
    strategy: Strategy


@router.post("", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
async def create_session(
    body: SessionCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    user_agent: Annotated[str | None, Header()] = None,
) -> SessionOut:
    session = await sessions_repo.start_session(
        db,
        strategy=settings.strategy,
        device_id=body.device_id,
        label=body.label,
        user_agent=user_agent[:500] if user_agent else None,
    )
    assert session.device_id is not None
    return SessionOut(id=session.id, device_id=session.device_id, strategy=settings.strategy)
