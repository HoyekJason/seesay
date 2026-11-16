"""WebRTC signaling (non-trickle: the answer already contains all ICE candidates).

POST /api/stream/offer  the phone publishes its video for a session (replaces any publisher)
POST /api/stream/watch  a dashboard tab receives the live video (any number of viewers)
GET  /api/stream/state  the current stream snapshot (the same data as the `stream.stats` event)
"""

import logging
from typing import Annotated, Literal
from uuid import UUID

from aiortc import RTCSessionDescription
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.deps import SessionLookup, get_session_lookup, get_streams
from app.streaming.manager import NoVideoTrackError, StreamManager

router = APIRouter(prefix="/api/stream", tags=["stream"])
logger = logging.getLogger(__name__)

MAX_SDP_BYTES = 64_000


class OfferIn(BaseModel):
    session_id: UUID
    sdp: str = Field(max_length=MAX_SDP_BYTES)
    type: Literal["offer"]


class WatchIn(BaseModel):
    sdp: str = Field(max_length=MAX_SDP_BYTES)
    type: Literal["offer"]
    session_id: UUID | None = Field(
        default=None, description="Pin to one session; omit to follow the current publisher"
    )


class AnswerOut(BaseModel):
    sdp: str
    type: str


@router.post("/offer", response_model=AnswerOut)
async def publish_offer(
    body: OfferIn,
    streams: Annotated[StreamManager, Depends(get_streams)],
    session_exists: Annotated[SessionLookup, Depends(get_session_lookup)],
) -> AnswerOut:
    if not await session_exists(body.session_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown session")
    try:
        answer = await streams.publish(
            body.session_id, RTCSessionDescription(sdp=body.sdp, type=body.type)
        )
    except NoVideoTrackError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except ValueError as exc:  # malformed SDP
        logger.warning("bad publisher offer: %s", exc)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid SDP offer") from exc
    return AnswerOut(sdp=answer.sdp, type=answer.type)


@router.post("/watch", response_model=AnswerOut)
async def watch(
    body: WatchIn,
    streams: Annotated[StreamManager, Depends(get_streams)],
) -> AnswerOut:
    try:
        answer = await streams.watch(
            RTCSessionDescription(sdp=body.sdp, type=body.type), session_id=body.session_id
        )
    except ValueError as exc:
        logger.warning("bad viewer offer: %s", exc)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid SDP offer") from exc
    return AnswerOut(sdp=answer.sdp, type=answer.type)


@router.get("/state")
async def stream_state(streams: Annotated[StreamManager, Depends(get_streams)]) -> dict:
    return streams.snapshot()
