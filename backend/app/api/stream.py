"""WebRTC signaling (non-trickle: the answer already contains all ICE candidates).

The phone does not publish over WebRTC: it sends still pictures on WS /ws/publish
(api/publish.py). Only the dashboard's viewer connection is negotiated here.

POST /api/stream/watch  a dashboard tab receives the live video (any number of viewers)
GET  /api/stream/state  the current stream snapshot (the same data as the `stream.stats` event)
"""

import logging
from typing import Annotated, Literal
from uuid import UUID

from aiortc import RTCSessionDescription
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.deps import get_streams
from app.streaming.manager import StreamManager

router = APIRouter(prefix="/api/stream", tags=["stream"])
logger = logging.getLogger(__name__)

MAX_SDP_BYTES = 64_000


class WatchIn(BaseModel):
    sdp: str = Field(max_length=MAX_SDP_BYTES)
    type: Literal["offer"]
    session_id: UUID | None = Field(
        default=None, description="Pin to one session; omit to follow the current publisher"
    )


class AnswerOut(BaseModel):
    sdp: str
    type: str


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
