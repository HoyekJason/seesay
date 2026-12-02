"""Questions, by text or by voice.

POST /api/questions                     JSON {"text", "session_id"?, "lang"?}
                                        or multipart: audio (.m4a), session_id?, lang?, app_lang?
                                        -> the spoken answer, its sources and step timings
POST /api/questions/{answer_id}/timings the phone's own timings for that answer
GET  /api/questions/history             newest first, with source frames and step timings

Voice: `lang` is the question's language when the app knows it (given to Whisper); without it
Whisper detects the language and that language is used for the answer. `app_lang` is the
language of "I didn't catch that" (empty or too unsure transcript, no model call).
The audio is read into memory, transcribed and dropped; it is never stored.
"""

import base64
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from app.api.deps import get_db
from app.assistant.service import (
    AskResult,
    QuestionService,
    SessionNotFoundError,
    SpeechUnavailableError,
    Timer,
)
from app.assistant.stt import AudioError
from app.core.config import Settings, get_settings
from app.database.repositories import questions as repo

router = APIRouter(prefix="/api/questions", tags=["questions"])


class QuestionIn(BaseModel):
    text: str = Field(min_length=1)
    session_id: UUID | None = None
    lang: Literal["en", "fr", "ar"] | None = None  # detected from the text when not given
    tts: bool = False  # the client wants the answer as ElevenLabs audio (0.9.1)


class VoiceFields(BaseModel):
    session_id: UUID | None = None
    lang: Literal["en", "fr", "ar"] | None = None  # given to Whisper; detected when missing
    app_lang: Literal["en", "fr", "ar"] | None = None  # for "I didn't catch that"
    tts: bool = False  # the phone wants the answer as ElevenLabs audio (0.9.1)


class WarningLogEntry(BaseModel):
    """One obstacle warning on the phone: said or dropped, and why (0.13.4)."""

    model_config = {"extra": "forbid"}

    text: str = Field(max_length=80)
    outcome: Literal[
        "spoken",
        "announced",
        "busy",
        "stopped",
        "dropped-extra",
        "dropped-old",
        "warnings-off",
        "timed-out",  # 0.13.4: the phrase never reported its end
    ]
    ago_s: float = Field(ge=0, le=86_400)


class ClientTimings(BaseModel):
    """Measured on the phone, in ms. Every field is optional; unknown fields are refused."""

    model_config = {"extra": "forbid"}

    stop_to_file_ms: float | None = Field(default=None, ge=0, le=120_000)  # recording stop → file
    upload_ms: float | None = Field(default=None, ge=0, le=120_000)  # request sent → answer back
    response_to_speech_ms: float | None = Field(default=None, ge=0, le=120_000)
    speech_ms: float | None = Field(default=None, ge=0, le=120_000)  # how long it spoke
    stop_to_speech_ms: float | None = Field(default=None, ge=0, le=120_000)  # the whole wait
    audio_bytes: int | None = Field(default=None, ge=0, le=50_000_000)
    # Playback log (0.13.4): why the answer stopped and what the player reported.
    speech_end: Literal["finished", "tap", "sos", "new-question", "ios-ended", "error"] | None = (
        None
    )
    audio_s: float | None = Field(default=None, ge=0, le=600)  # the MP3's length
    audio_position_s: float | None = Field(default=None, ge=0, le=600)  # how far it played
    ios_paused: bool | None = None  # the player paused without a stop or the end
    warnings: list[WarningLogEntry] | None = Field(default=None, max_length=20)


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
    intent: Literal["now", "past", "repeat", "none"]  # none: not understood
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
    input: Literal["text", "voice"] = "text"
    stt: dict | None = None  # voice: model, language, confidence, audio length
    provider_requests: int = 0  # requests sent to Gemini: 2 = retried once after a 503
    client_latency_ms: dict[str, Any] | None = None  # the phone's timings and log, when sent
    # The spoken answer (0.9.1): ElevenLabs MP3 as base64 when asked for and available; else
    # null and the phone speaks with its own voice. voice_note says why there is no audio.
    voice: Literal["elevenlabs", "device"] = "device"
    voice_note: str | None = None
    audio_base64: str | None = None
    audio_mime: str | None = None
    tts_credits: int | None = None
    tts_bytes: int | None = None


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
        input=result.input_kind,  # type: ignore[arg-type]
        stt=result.stt,
        provider_requests=result.provider_requests,
        voice=result.voice,  # type: ignore[arg-type]
        voice_note=result.voice_note,
        audio_base64=base64.b64encode(result.audio).decode() if result.audio else None,
        audio_mime=result.audio_mime,
        tts_credits=result.tts_credits,
        tts_bytes=len(result.audio) if result.audio else None,
    )


@router.post("", response_model=AnswerOut)
async def ask_question(
    request: Request,
    service: Annotated[QuestionService, Depends(get_question_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AnswerOut:
    """JSON text question, or a multipart voice question (field `audio`). OCR enrichment is
    paused from the moment the request is received until the answer is returned."""
    async with service.ocr_paused():
        return await _ask(request, service, settings)


async def _ask(request: Request, service: QuestionService, settings: Settings) -> AnswerOut:
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        return await _ask_voice(request, service, settings)
    try:
        body = QuestionIn.model_validate(await request.json())
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _first_error(exc)) from exc
    text = " ".join(body.text.split())
    if not text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The question is empty")
    if len(text) > settings.question_max_chars:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The question is longer than {settings.question_max_chars} characters",
        )
    try:
        result = await service.ask(
            text, session_id=body.session_id, language=body.lang, want_audio=body.tts
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from exc
    return answer_out(result)


async def _ask_voice(request: Request, service: QuestionService, settings: Settings) -> AnswerOut:
    timer = Timer()
    limit = settings.question_max_audio_bytes
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit + 64 * 1024:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"Audio larger than {limit} bytes")
    form = await request.form()
    audio = form.get("audio")
    if not isinstance(audio, UploadFile):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Missing audio file")
    data = await audio.read(limit + 1)
    await form.close()
    if len(data) > limit:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"Audio larger than {limit} bytes")
    try:
        fields = VoiceFields.model_validate(
            {k: v for k, v in form.items() if k != "audio" and isinstance(v, str) and v}
        )
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _first_error(exc)) from exc
    timer.lap("upload_read")
    try:
        result = await service.ask_voice(
            data,
            session_id=fields.session_id,
            language=fields.lang,
            app_language=fields.app_lang,
            timer=timer,
            want_audio=fields.tts,
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from exc
    except AudioError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except SpeechUnavailableError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Speech-to-text model not loaded"
        ) from exc
    return answer_out(result)


@router.post("/{answer_id}/timings", status_code=status.HTTP_204_NO_CONTENT)
async def save_client_timings(
    answer_id: UUID,
    body: ClientTimings,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    """The phone reports how long its own steps took (recording stop → speech start)."""
    if not await repo.set_client_latency(db, answer_id, body.model_dump(exclude_none=True)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Answer not found")


def _source_age(
    parts: dict | None, captured_at: datetime | None, asked_at: datetime
) -> float | None:
    """The picture's age when the answer used it (recorded since 0.6.2). Older rows only have
    the question time, which is taken before speech-to-text: never show a negative age."""
    if parts and isinstance(parts.get("age_s"), int | float):
        return round(float(parts["age_s"]), 1)
    if captured_at is None:
        return None
    return max(0.0, round((asked_at - captured_at).total_seconds(), 1))


def _first_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        error = exc.errors()[0]
        where = ".".join(str(part) for part in error.get("loc", ()))
        return f"{where}: {error.get('msg')}" if where else str(error.get("msg"))
    return 'Body must be JSON: {"text": ...}'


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
                        age_s=_source_age(s.score_parts, s.captured_at, question.asked_at),
                        rank=s.rank,
                        score=s.score,
                        score_parts=s.score_parts,
                        thumb_url=_thumb(s.frame_id, visible),
                    )
                    for s in sources
                ],
                latency_ms=answer.latency,
                input=question.input,  # type: ignore[arg-type]
                stt=question.stt,
                client_latency_ms=answer.client_latency,
                provider_requests=answer.provider_requests,
                voice="elevenlabs" if answer.tts_chars else "device",
                tts_credits=answer.tts_credits,
                tts_bytes=answer.tts_bytes,
            )
        )
    return History(items=items, total=total, limit=limit, offset=offset)
