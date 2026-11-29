"""Questions, answers and their source frames (kept for the evaluation)."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models import (
    Answer,
    AnswerSource,
    DetectedObject,
    Frame,
    OcrResult,
    Question,
    Session,
)


@dataclass(frozen=True, slots=True)
class NewSource:
    kind: str  # stored | live
    frame_id: UUID | None
    captured_at: datetime | None
    rank: int
    score: float | None
    score_parts: dict | None


async def count_requests_since(session_factory: async_sessionmaker, since: datetime) -> int:
    """Requests sent to the quota-limited provider since `since` (a retried answer counts 2)."""
    async with session_factory() as db:
        return (
            await db.scalar(
                select(func.coalesce(func.sum(Answer.provider_requests), 0)).where(
                    Answer.provider_requested_at >= since
                )
            )
            or 0
        )


async def tts_usage_since(session_factory: async_sessionmaker, since: datetime) -> tuple[int, int]:
    """(characters sent to ElevenLabs, credits it charged) since `since` (0.9.1)."""
    async with session_factory() as db:
        row = (
            await db.execute(
                select(
                    func.coalesce(func.sum(Answer.tts_chars), 0),
                    func.coalesce(func.sum(Answer.tts_credits), 0),
                ).where(Answer.created_at >= since, Answer.tts_chars > 0)
            )
        ).one()
    return int(row[0]), int(row[1])


async def session_exists(db: AsyncSession, session_id: UUID) -> bool:
    return await db.get(Session, session_id) is not None


async def newest_visible_frame(db: AsyncSession, now: datetime) -> Frame | None:
    return await db.scalar(
        select(Frame)
        .where(Frame.status == "active", Frame.expires_at > now)
        .order_by(Frame.captured_at.desc())
        .limit(1)
    )


async def frames_by_id(db: AsyncSession, ids: list[UUID], now: datetime) -> dict[UUID, Frame]:
    rows = await db.scalars(
        select(Frame).where(Frame.id.in_(ids), Frame.status == "active", Frame.expires_at > now)
    )
    return {frame.id: frame for frame in rows}


async def texts_and_labels(
    db: AsyncSession, ids: list[UUID]
) -> tuple[dict[UUID, list[OcrResult]], dict[UUID, list[str]]]:
    texts: dict[UUID, list[OcrResult]] = {i: [] for i in ids}
    labels: dict[UUID, list[str]] = {i: [] for i in ids}
    for row in await db.scalars(
        select(OcrResult)
        .where(OcrResult.frame_id.in_(ids))
        .order_by(OcrResult.confidence.desc(), OcrResult.id)
    ):
        texts[row.frame_id].append(row)
    for row in await db.scalars(
        select(DetectedObject)
        .where(DetectedObject.frame_id.in_(ids))
        .order_by(DetectedObject.confidence.desc(), DetectedObject.id)
    ):
        if row.label not in labels[row.frame_id]:
            labels[row.frame_id].append(row.label)
    return texts, labels


async def save(
    session_factory: async_sessionmaker,
    question: Question,
    answer: Answer,
    sources: list[NewSource],
) -> None:
    async with session_factory() as db, db.begin():
        db.add(question)
        await db.flush()
        db.add(answer)
        await db.flush()
        for source in sources:
            db.add(
                AnswerSource(
                    answer_id=answer.id,
                    frame_id=source.frame_id,
                    kind=source.kind,
                    captured_at=source.captured_at,
                    rank=source.rank,
                    score=source.score,
                    score_parts=source.score_parts,
                )
            )


async def last_answer(db: AsyncSession, session_id: UUID | None) -> tuple[Question, Answer] | None:
    """The newest question and its answer: in that session when one is given, else the newest
    of all (a question asked without a stream). For "repeat that"."""
    query = select(Question, Answer).join(Answer, Answer.question_id == Question.id)
    if session_id is not None:
        query = query.where(Question.session_id == session_id)
    row = (await db.execute(query.order_by(Question.asked_at.desc()).limit(1))).first()
    return None if row is None else (row[0], row[1])


async def history(
    db: AsyncSession, *, limit: int, offset: int
) -> tuple[list[tuple[Question, Answer, list[AnswerSource]]], int]:
    total = await db.scalar(select(func.count()).select_from(Question)) or 0
    rows = (
        await db.execute(
            select(Question, Answer)
            .join(Answer, Answer.question_id == Question.id)
            .order_by(Question.asked_at.desc(), Question.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    answer_ids = [answer.id for _, answer in rows]
    sources: dict[UUID, list[AnswerSource]] = {i: [] for i in answer_ids}
    if answer_ids:
        for source in await db.scalars(
            select(AnswerSource)
            .where(AnswerSource.answer_id.in_(answer_ids))
            .order_by(AnswerSource.rank)
        ):
            sources[source.answer_id].append(source)
    return [(q, a, sources[a.id]) for q, a in rows], total


async def set_client_latency(db: AsyncSession, answer_id: UUID, timings: dict) -> bool:
    answer = await db.get(Answer, answer_id)
    if answer is None:
        return False
    answer.client_latency = timings
    return True
