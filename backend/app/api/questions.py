"""Questions (text for now; voice in the next part).

POST /api/questions          {"text", "session_id"?, "lang"?} -> the spoken answer and its sources
GET  /api/questions/history  newest first, with each answer's source frames and step timings
"""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.assistant.service import AskResult, QuestionService, SessionNotFoundError
from app.core.config import Settings, get_settings
from app.database.repositories import questions as repo

router = APIRouter(prefix="/api/questions", tags=["questions"])


class QuestionIn(BaseModel):
    text: str = Field(min_length=1)
    session_id: UUID | None = None
    lang: Literal["en", "fr"] | None = None  # detected from the text when not given


class SourceOut(BaseModel):
    kind: Literal["stored", "live"]
    frame_id: UUID | None  # None: the live picture (never stored), or the frame has expired
    captured_at: datetime | None
    age_s: float | None  # at the time of the question
    rank: int
    score: float | None
    score_parts: dict | None
    thumb_url: str | None  # only while the frame is still stored


class AnswerOut(BaseModel):
    question_id: UUID
    answer_id: UUID
    question: str
    language: str
    intent: Literal["now", "past"]
    route_keyword: str | None
    answer: str
    uncertain: bool
    status: str
    provider: str
    model: str | None
    safety_rewritten: bool
    asked_at: datetime
    sources: list[SourceOut]
    latency_ms: dict[str, float]


class History(BaseModel):
    items: list[AnswerOut]
    total: int
    limit: int
    offset: int


def get_question_service(request: Request) -> QuestionService:
    return request.app.state.questions


def _thumb(frame_id: UUID | None, visible: set[UUID]) -> str | None:
    return f"/api/frames/{frame_id}/thumb" if frame_id in visible else None


def answer_out(result: AskResult) -> AnswerOut:
    return AnswerOut(
        question_id=result.question_id,
        answer_id=result.answer_id,
        question=result.question,
        language=result.language,
        intent=result.intent,  # type: ignore[arg-type]
        route_keyword=result.route_keyword,
        answer=result.answer,
        uncertain=result.uncertain,
        status=result.status,
        provider=result.provider,
        model=result.model,
        safety_rewritten=result.safety_rewritten,
        asked_at=result.asked_at,
        sources=[
            SourceOut(
                kind=s.kind,  # type: ignore[arg-type]
                frame_id=s.frame_id,
                captured_at=s.captured_at,
                age_s=s.age_s,
                rank=s.rank,
                score=s.score,
                score_parts=s.score_parts,
                thumb_url=f"/api/frames/{s.frame_id}/thumb" if s.frame_id else None,
            )
            for s in result.sources
        ],
        latency_ms=result.latency_ms,
    )


@router.post("", response_model=AnswerOut)
async def ask_question(
    body: QuestionIn,
    service: Annotated[QuestionService, Depends(get_question_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AnswerOut:
    text = " ".join(body.text.split())
    if not text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The question is empty")
    if len(text) > settings.question_max_chars:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The question is longer than {settings.question_max_chars} characters",
        )
    try:
        result = await service.ask(text, session_id=body.session_id, language=body.lang)
    except SessionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from exc
    return answer_out(result)


@router.get("/history", response_model=History)
async def question_history(
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> History:
    rows, total = await repo.history(db, limit=limit, offset=offset)
    now = datetime.now(UTC)
    frame_ids = [s.frame_id for _, _, sources in rows for s in sources if s.frame_id]
    visible = set(await repo.frames_by_id(db, frame_ids, now)) if frame_ids else set()
    items = []
    for question, answer, sources in rows:
        items.append(
            AnswerOut(
                question_id=question.id,
                answer_id=answer.id,
                question=question.text,
                language=question.language,
                intent=question.intent,  # type: ignore[arg-type]
                route_keyword=question.route_keyword,
                answer=answer.text,
                uncertain=answer.uncertain,
                status=answer.status,
                provider=answer.provider,
                model=answer.model,
                safety_rewritten=answer.safety_rewritten,
                asked_at=question.asked_at,
                sources=[
                    SourceOut(
                        kind=s.kind,  # type: ignore[arg-type]
                        frame_id=s.frame_id,
                        captured_at=s.captured_at,
                        age_s=(
                            None
                            if s.captured_at is None
                            else round((question.asked_at - s.captured_at).total_seconds(), 1)
                        ),
                        rank=s.rank,
                        score=s.score,
                        score_parts=s.score_parts,
                        thumb_url=_thumb(s.frame_id, visible),
                    )
                    for s in sources
                ],
                latency_ms=answer.latency,
            )
        )
    return History(items=items, total=total, limit=limit, offset=offset)
