"""Answer a question: language -> route -> evidence -> (quota) -> model -> safety -> store.

    now   the newest BLURRED live picture (`latest_blurred_frame()`), if at most NOW_MAX_AGE_S
          old; else the newest stored keyframe if it is that recent; else an honest "I don't
          have a current view" (no model call).
    past  search over stored frames (text + meaning + recency); the top hits, at most
          ASSISTANT_MAX_IMAGES images. No hit -> "I haven't seen anything like that" (no call).

    repeat  "repeat that", "I didn't hear", "répète": the last answer (of the session) is said
          again word for word, in its own language — no evidence, no model call, no quota.
          Nothing answered yet -> "I haven't answered anything yet".

Voice questions (`ask_voice`) are transcribed first (faster-whisper, assistant/stt.py). An
empty or too unsure transcript gets "I didn't catch that" in the app's language — no routing,
no model call. Otherwise the transcript is asked like a text question, in Whisper's language.

Spoken answer (0.9.1): when the client asks for it (`want_audio`), the filtered answer text is
turned into speech by ElevenLabs (assistant/tts.py) within ELEVENLABS_TIMEOUT_S and under the
daily character limit; otherwise, or on any error, there is no audio and the phone speaks with
its own voice. The `tts` step time, characters, credits and audio size are stored.

Every answer — the model's and each fixed sentence — goes through the safety filter
(`assistant/safety.py`). Each step's time is stored with the answer (`answers.latency`, ms).
Heavy work (text embedding, JPEG encoding, reading stored images) runs in threads, never on
the event loop.
"""

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

import cv2
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.assistant.language import Language, detect_language
from app.assistant.llm.base import Answer as LlmAnswer
from app.assistant.llm.base import BlurredJpeg, Context, Evidence, TextLine, VisionLLM
from app.assistant.prompts import ARABIC_STYLES, fixed, variant
from app.assistant.quota import GeminiQuota
from app.assistant.router import Route, route
from app.assistant.safety import filter_answer
from app.assistant.stt import Transcriber, Transcript
from app.assistant.tts import Speech, TextToSpeech
from app.core.config import Settings
from app.core.events import EventBus
from app.database.models import Answer, Frame, Question
from app.database.repositories import questions as repo
from app.processing.keeper import KeeperGate
from app.retrieval.embeddings import TextEmbedder
from app.retrieval.search import SearchHit, SearchQuery, Weights, search_frames
from app.storage.s3 import S3Storage
from app.streaming.manager import StreamManager

logger = logging.getLogger(__name__)

STEPS = (
    "language", "route", "embed", "search", "frames", "quota", "model", "safety", "tts", "store",
)  # fmt: skip


class SessionNotFoundError(LookupError):
    pass


class OcrPauser(Protocol):
    """The enrichment queue: OCR is paused while a question is answered."""

    def pause(self) -> None: ...
    def resume(self) -> None: ...


class SpeechUnavailableError(RuntimeError):
    """No speech-to-text model is loaded."""


@dataclass(slots=True)
class Timer:
    steps: dict[str, float] = field(default_factory=dict)
    started: float = field(default_factory=time.perf_counter)
    _mark: float = field(default_factory=time.perf_counter)

    def lap(self, step: str) -> None:
        now = time.perf_counter()
        self.steps[step] = round(self.steps.get(step, 0.0) + (now - self._mark) * 1000, 2)
        self._mark = now

    def total(self) -> dict[str, float]:
        return {**self.steps, "total": round((time.perf_counter() - self.started) * 1000, 2)}


@dataclass(frozen=True, slots=True)
class SourceOut:
    kind: str
    frame_id: UUID | None
    captured_at: datetime | None
    age_s: float | None
    rank: int
    score: float | None
    score_parts: dict | None


@dataclass(frozen=True, slots=True)
class AskResult:
    question_id: UUID
    answer_id: UUID
    question: str
    language: Language
    intent: str
    route_keyword: str | None
    answer: str
    uncertain: bool
    status: str
    provider: str
    model: str | None
    safety_rewritten: bool
    sources: list[SourceOut]
    latency_ms: dict[str, float]
    asked_at: datetime
    input_kind: str = "text"
    stt: dict | None = None
    provider_requests: int = 0  # requests sent to the provider (2 = retried after a 503)
    audio: bytes | None = None  # the spoken answer (ElevenLabs), when asked for and available
    audio_mime: str | None = None
    voice: str = "device"  # elevenlabs | device (the phone's own voice)
    voice_note: str | None = None  # why there is no ElevenLabs audio, when it was asked for
    tts_credits: int | None = None


class QuestionService:
    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker,
        storage: S3Storage,
        streams: StreamManager | Any,
        text_embedder: TextEmbedder | None,
        provider: VisionLLM,
        quota: GeminiQuota | None,
        bus: EventBus,
        transcriber: Transcriber | None = None,
        ocr_pauser: OcrPauser | None = None,
        tts: TextToSpeech | None = None,
        keeper: KeeperGate | None = None,
        arabic_style: Callable[[], str | None] | None = None,
    ) -> None:
        self._settings = settings
        self._sessions = session_factory
        self._storage = storage
        self._streams = streams
        self._embedder = text_embedder
        self._provider = provider
        self._quota = quota
        self._bus = bus
        self._transcriber = transcriber
        self._ocr = ocr_pauser
        self._tts = tts
        self._keeper = keeper  # the enrolled keeper's name, as text, when recognised (0.10.0)
        # The phone's Arabic style (0.13.2): "standard" or "lebanese"; read per question.
        self._arabic_style = arabic_style

    async def ask(
        self,
        text: str,
        *,
        session_id: UUID | None = None,
        language: Language | None = None,
        input_kind: str = "text",
        extra_latency: dict[str, float] | None = None,
        timer: Timer | None = None,
        stt: dict | None = None,
        asked_at: datetime | None = None,
        want_audio: bool = False,
    ) -> AskResult:
        timer = timer or Timer()
        asked_at = asked_at or datetime.now(UTC)
        text = " ".join(text.split())
        if session_id is not None and stt is None:  # voice: checked before transcribing
            await self._check_session(session_id)
        lang: Language = language or detect_language(text)
        timer.lap("language")
        decided = route(text)
        timer.lap("route")

        if decided.intent == "repeat":
            return await self._repeat(
                text, lang, decided, session_id, input_kind, asked_at, timer, extra_latency, stt,
                want_audio,
            )  # fmt: skip

        if decided.intent == "now":
            evidence, status = await self._now_evidence(lang, timer)
            weak = False
        else:
            evidence, status, weak = await self._past_evidence(text, lang, timer)

        llm: LlmAnswer | None = None
        requested_at: datetime | None = None
        requests = 0
        if status == "ok":
            llm, status, requested_at, requests = await self._call_model(
                text,
                lang,
                evidence,
                Context(decided.intent, weak, {"arabic_style": self._style(lang)}),
                timer,
            )

        if status == "ok" and llm is not None:
            spoken_source = llm.text
            uncertain = llm.uncertain or weak
        else:
            minutes = self._settings.frame_retention_minutes
            spoken_source = fixed(status, variant(lang, self._style(lang)), minutes=minutes)
            uncertain = True
        safe = filter_answer(spoken_source, variant(lang, self._style(lang)))
        timer.lap("safety")

        result = await self._store(
            text=text,
            lang=lang,
            decided=decided,
            session_id=session_id,
            input_kind=input_kind,
            asked_at=asked_at,
            spoken=safe.text,
            model_text=llm.text if llm is not None and llm.text else None,
            uncertain=uncertain,
            status=status,
            llm=llm,
            requested_at=requested_at,
            requests=requests,
            safety_rewritten=safe.rewritten,
            evidence=evidence,
            timer=timer,
            extra_latency=extra_latency or {},
            stt=stt,
            want_audio=want_audio,
        )
        self._publish(result)
        return result

    @contextlib.asynccontextmanager
    async def ocr_paused(self) -> AsyncIterator[None]:
        """OCR enrichment is paused from the moment a question is received until its answer is
        returned (frames are still stored, blurred and embedded)."""
        if self._ocr is None:
            yield
            return
        self._ocr.pause()
        try:
            yield
        finally:
            self._ocr.resume()

    async def _check_session(self, session_id: UUID) -> None:
        async with self._sessions() as db:
            if not await repo.session_exists(db, session_id):
                raise SessionNotFoundError(str(session_id))

    def _publish(self, result: "AskResult") -> None:
        self._bus.publish(
            "question.answered",
            question_id=str(result.question_id),
            intent=result.intent,
            language=result.language,
            status=result.status,
            uncertain=result.uncertain,
            total_ms=result.latency_ms.get("total"),
        )

    async def ask_voice(
        self,
        audio: bytes,
        *,
        session_id: UUID | None = None,
        language: Language | None = None,
        app_language: Language | None = None,
        timer: Timer | None = None,
        want_audio: bool = False,
    ) -> AskResult:
        """Transcribe, then answer like a text question. `language`: the question's language
        when the app knows it (given to Whisper); otherwise Whisper's detected language is used.
        `app_language`: the language of "I didn't catch that"."""
        if self._transcriber is None:
            raise SpeechUnavailableError("no speech-to-text model loaded")
        timer = timer or Timer()
        asked_at = datetime.now(UTC)
        if session_id is not None:
            await self._check_session(session_id)
        timer.lap("checks")
        transcript: Transcript = await asyncio.to_thread(
            self._transcriber.transcribe, audio, language
        )  # AudioError propagates: the API answers 422
        timer.lap("stt")  # decoding + transcription: split into the two parts
        whole = timer.steps["stt"]
        timer.steps["stt_decode"] = min(transcript.decode_ms, whole)
        timer.steps["stt"] = round(whole - timer.steps["stt_decode"], 2)
        stt = {
            "model": transcript.model or self._transcriber.model_name,
            "text": transcript.text,
            "language": transcript.language,
            "language_given": transcript.language_given,
            "language_probability": transcript.language_probability,
            "avg_logprob": transcript.avg_logprob,
            "no_speech_prob": transcript.no_speech_prob,
            "audio_s": transcript.audio_s,
            "transcribe_ms": transcript.transcribe_ms,
            # Whisper was given hint phrases for this language (STT_HINTS_EN / _FR).
            "hints": bool(
                {"fr": self._settings.stt_hints_fr, "en": self._settings.stt_hints_en}.get(
                    transcript.language, ""
                ).strip()
            ),
        }
        settings = self._settings
        if transcript.understood(settings.stt_min_avg_logprob, settings.stt_max_no_speech_prob):
            return await self.ask(
                transcript.text,
                session_id=session_id,
                language=transcript.language,  # type: ignore[arg-type]
                input_kind="voice",
                timer=timer,
                stt=stt,
                asked_at=asked_at,
                want_audio=want_audio,
            )
        # Empty or too unsure: no routing, no model call.
        lang: Language = app_language or language or "en"
        wording = variant(lang, self._style(lang))
        safe = filter_answer(fixed("not_understood", wording), wording)
        timer.lap("safety")
        result = await self._store(
            text=transcript.text,
            lang=lang,
            decided=Route("none", None),
            session_id=session_id,
            input_kind="voice",
            asked_at=asked_at,
            spoken=safe.text,
            model_text=None,
            uncertain=True,
            status="not_understood",
            llm=None,
            requested_at=None,
            safety_rewritten=safe.rewritten,
            evidence=[],
            timer=timer,
            extra_latency={},
            stt=stt,
            want_audio=want_audio,
        )
        self._publish(result)
        return result

    async def _repeat(
        self,
        text: str,
        lang: Language,
        decided: Route,
        session_id: UUID | None,
        input_kind: str,
        asked_at: datetime,
        timer: Timer,
        extra_latency: dict[str, float] | None,
        stt: dict | None,
        want_audio: bool = False,
    ) -> AskResult:
        """Say the last answer again. It is spoken in the language it was given in (the phone
        picks the voice from the result's language)."""
        async with self._sessions() as db:
            last = await repo.last_answer(db, session_id)
        timer.lap("frames")
        if last is None:
            status = "nothing_to_repeat"
            spoken_source, uncertain = fixed(status, variant(lang, self._style(lang))), True
        else:
            previous_question, previous = last
            lang = previous_question.language  # type: ignore[assignment]
            spoken_source, status, uncertain = previous.text, "repeated", previous.uncertain
        # already filtered once; every answer passes
        safe = filter_answer(spoken_source, variant(lang, self._style(lang)))
        timer.lap("safety")
        result = await self._store(
            text=text,
            lang=lang,
            decided=decided,
            session_id=session_id,
            input_kind=input_kind,
            asked_at=asked_at,
            spoken=safe.text,
            model_text=None,
            uncertain=uncertain,
            status=status,
            llm=None,
            requested_at=None,
            safety_rewritten=safe.rewritten,
            evidence=[],
            timer=timer,
            extra_latency=extra_latency or {},
            stt=stt,
            want_audio=want_audio,
        )
        self._publish(result)
        return result

    # ------------------------------------------------------------------ evidence

    async def _now_evidence(self, lang: Language, timer: Timer) -> tuple[list[Evidence], str]:
        limit = self._settings.now_max_age_s
        live = self._streams.latest_blurred_frame() if self._streams is not None else None
        if live is not None and live.age_s() <= limit:
            jpeg = await asyncio.to_thread(_encode_video_frame, live.frame)
            timer.lap("frames")
            return [
                Evidence(
                    image=BlurredJpeg.from_live_blurred(jpeg),
                    kind="live",
                    captured_at=live.capture_time,
                    age_s=round(live.age_s(), 2),
                    keeper=self._keeper_name() if live.keeper_seen else None,
                )
            ], "ok"
        # No recent live picture: the newest stored keyframe, if it is just as recent.
        now = datetime.now(UTC)
        async with self._sessions() as db:
            newest = await repo.newest_visible_frame(db, now)
        if newest is not None and (now - newest.captured_at).total_seconds() <= limit:
            evidence = await self._stored_evidence([(newest, None, 1)], now)
            timer.lap("frames")
            if evidence:
                return evidence, "ok"
        timer.lap("frames")
        return [], "no_live_frame"

    async def _past_evidence(
        self, text: str, lang: Language, timer: Timer
    ) -> tuple[list[Evidence], str, bool]:
        vector = None
        if self._embedder is not None:
            try:
                vector = await asyncio.to_thread(self._embedder.embed_text, text)
            except Exception:
                logger.exception("text embedding failed: searching by text and time only")
        timer.lap("embed")
        now = datetime.now(UTC)
        settings = self._settings
        async with self._sessions() as db:
            hits = await search_frames(
                db,
                SearchQuery(q=text, limit=min(settings.thresholds.retrieval_top_k, 5)),
                query_vector=vector,
                weights=Weights.from_settings(settings),
                now=now,
                max_scan=settings.search_max_scan,
            )
            timer.lap("search")
            frames = await repo.frames_by_id(db, [h.frame_id for h in hits], now)
        chosen = [
            (frames[h.frame_id], h, rank)
            for rank, h in enumerate(hits[: settings.assistant_max_images], start=1)
            if h.frame_id in frames
        ]
        evidence = await self._stored_evidence(chosen, now) if chosen else []
        timer.lap("frames")
        if not evidence:
            return [], "no_evidence", True
        weak = evidence[0].score is not None and (
            evidence[0].score["total"] < settings.search_weak_below
        )
        return evidence, "ok", weak

    async def _stored_evidence(
        self, chosen: list[tuple[Frame, SearchHit | None, int]], now: datetime
    ) -> list[Evidence]:
        ids = [frame.id for frame, _, _ in chosen]
        async with self._sessions() as db:
            texts, labels = await repo.texts_and_labels(db, ids)
        images = await asyncio.gather(
            *(asyncio.to_thread(self._read_image, frame.object_key) for frame, _, _ in chosen)
        )
        evidence = []
        keeper_name = self._keeper_name()
        for (frame, hit, rank), jpeg in zip(chosen, images, strict=True):
            if jpeg is None:  # deleted by retention meanwhile
                continue
            try:
                # The keeper's face is unblurred in the stored image: blurred again here.
                image = await asyncio.to_thread(
                    BlurredJpeg.from_stored,
                    jpeg,
                    frame.keeper_boxes,
                    self._keeper.model_copy if self._keeper is not None else None,
                )
            except Exception:
                logger.warning("stored frame %s could not be re-blurred: not sent", frame.id)
                continue
            evidence.append(
                Evidence(
                    image=image,
                    kind="stored",
                    captured_at=frame.captured_at,
                    age_s=round((now - frame.captured_at).total_seconds(), 1),
                    frame_id=frame.id,
                    texts=tuple(TextLine(t.text, t.confidence) for t in texts[frame.id][:8]),
                    labels=tuple(labels[frame.id][:10]),
                    score=hit.score.as_dict() if hit is not None else None,
                    rank=rank,
                    keeper=keeper_name if frame.keeper_visible else None,
                )
            )
        return evidence

    def _style(self, lang: str) -> str | None:
        """The phone's Arabic style for an Arabic question (None for other languages)."""
        if lang != "ar" or self._arabic_style is None:
            return None
        style = self._arabic_style()
        return style if style in ARABIC_STYLES else "standard"

    def _keeper_name(self) -> str | None:
        """The keeper's name while the exception is on. Off: nobody is named, as before."""
        return self._keeper.active_name if self._keeper is not None else None

    def _read_image(self, key: str) -> bytes | None:
        try:
            return self._storage.get_bytes(key)
        except Exception:
            logger.warning("stored frame %s could not be read", key)
            return None

    # ------------------------------------------------------------------ model

    async def _call_model(
        self, text: str, lang: Language, evidence: list[Evidence], context: Context, timer: Timer
    ) -> tuple[LlmAnswer | None, str, datetime | None, int]:
        """(answer, status, time of the first request, number of requests sent).

        One request. Only when a quota-limited provider (Gemini) answers 503 — overloaded, usually
        brief — one more request is sent after GEMINI_RETRY_DELAY_S, if at least
        GEMINI_RETRY_MIN_TIME_S of the GEMINI_TIMEOUT_S budget is left and the quota allows it.
        Never after a 429 or any other error, never a third request."""
        provider = self._provider
        settings = self._settings
        requested_at = None
        requests = 0
        if provider.quota_limited and self._quota is not None:
            refusal = await self._quota.reserve()
            timer.lap("quota")
            if refusal is not None:
                return None, refusal, None, 0
            requested_at = datetime.now(UTC)
        started = time.perf_counter()
        answer = await self._ask_provider(text, lang, evidence, context, None)
        requests = 1 if requested_at is not None else 0
        timer.lap("model")

        if not answer.ok and answer.error == "http_503" and provider.quota_limited:
            left = settings.gemini_timeout_s - (time.perf_counter() - started)
            left -= settings.gemini_retry_delay_s
            refusal = None
            if not settings.gemini_retry_on_503 or left < settings.gemini_retry_min_time_s:
                refusal = "no_time"
            elif self._quota is not None:
                refusal = await self._quota.reserve()
            if refusal is None:
                requests += 1
                await asyncio.sleep(settings.gemini_retry_delay_s)
                timer.lap("retry_wait")
                answer = await self._ask_provider(text, lang, evidence, context, left)
                timer.lap("model_retry")
            else:
                logger.info("Gemini 503 not retried: %s", refusal)

        if not answer.ok:
            return answer, "provider_error", requested_at, requests
        return answer, "ok", requested_at, requests

    async def _ask_provider(
        self,
        text: str,
        lang: Language,
        evidence: list[Evidence],
        context: Context,
        timeout_s: float | None,
    ) -> LlmAnswer:
        provider = self._provider
        try:
            if timeout_s is None:
                return await provider.answer(text, lang, evidence, context)
            return await provider.answer(text, lang, evidence, context, timeout_s=timeout_s)
        except Exception as exc:  # providers should not raise; never let one break the answer
            logger.exception("vision provider %s raised", provider.name)
            return LlmAnswer("", True, provider.name, provider.model, False, type(exc).__name__)

    # ------------------------------------------------------------------ storage

    async def _store(
        self,
        *,
        text: str,
        lang: Language,
        decided: Route,
        session_id: UUID | None,
        input_kind: str,
        asked_at: datetime,
        spoken: str,
        model_text: str | None,
        uncertain: bool,
        status: str,
        llm: LlmAnswer | None,
        requested_at: datetime | None,
        safety_rewritten: bool,
        evidence: list[Evidence],
        requests: int = 0,
        timer: Timer,
        extra_latency: dict[str, float],
        stt: dict | None = None,
        want_audio: bool = False,
    ) -> AskResult:
        speech, voice_note = (
            (await self._speak(spoken, lang, timer)) if want_audio else (None, None)
        )
        question = Question(
            id=uuid.uuid4(),
            session_id=session_id,
            text=text,
            language=lang,
            intent=decided.intent,
            route_keyword=decided.keyword,
            input=input_kind,
            asked_at=asked_at,
            stt=stt,
        )
        sources = [
            repo.NewSource(
                kind=e.kind,
                frame_id=e.frame_id,
                captured_at=e.captured_at,
                rank=e.rank,
                score=None if e.score is None else e.score["total"],
                # age_s: how old the picture was when it was used for this answer. The question
                # time is taken when the upload arrives (before speech-to-text), so a live
                # picture taken afterwards would otherwise look newer than the question.
                score_parts={**(e.score or {}), "age_s": e.age_s},
            )
            for e in evidence
        ]
        answer_id = uuid.uuid4()
        provider = self._provider
        try:
            # The latency row is written with the store step still running: it is measured
            # up to here and the store time is added to the returned copy.
            latency = {**extra_latency, **timer.total()}
            answer = Answer(
                id=answer_id,
                question_id=question.id,
                text=spoken,
                model_text=model_text,
                uncertain=uncertain,
                status=status,
                error=llm.error if llm is not None else None,
                provider=llm.provider if llm is not None else provider.name,
                model=llm.model if llm is not None else provider.model,
                provider_requested_at=requested_at,
                provider_requests=requests,
                safety_rewritten=safety_rewritten,
                latency=latency,
                tts_chars=len(spoken) if speech is not None else 0,
                tts_credits=speech.credits if speech is not None else None,
                tts_bytes=len(speech.audio) if speech is not None else None,
            )
            await repo.save(self._sessions, question, answer, sources)
        finally:
            if self._quota is not None:
                for _ in range(requests):  # every request sent is now in the database
                    self._quota.release()
        timer.lap("store")
        latency = {**extra_latency, **timer.total()}
        return AskResult(
            question_id=question.id,
            answer_id=answer_id,
            question=text,
            language=lang,
            intent=decided.intent,
            route_keyword=decided.keyword,
            answer=spoken,
            uncertain=uncertain,
            status=status,
            provider=answer.provider,
            model=answer.model,
            safety_rewritten=safety_rewritten,
            sources=[
                SourceOut(
                    kind=e.kind,
                    frame_id=e.frame_id,
                    captured_at=e.captured_at,
                    age_s=e.age_s,
                    rank=e.rank,
                    score=None if e.score is None else e.score["total"],
                    score_parts=e.score,
                )
                for e in evidence
            ],
            latency_ms=latency,
            asked_at=asked_at,
            input_kind=input_kind,
            stt=stt,
            provider_requests=requests,
            audio=speech.audio if speech is not None else None,
            audio_mime=speech.mime if speech is not None else None,
            voice="elevenlabs" if speech is not None else "device",
            voice_note=voice_note,
            tts_credits=speech.credits if speech is not None else None,
        )

    # ------------------------------------------------------------------ voice (0.9.1)

    async def _speak(
        self, text: str, lang: Language, timer: Timer
    ) -> tuple[Speech | None, str | None]:
        """The answer as ElevenLabs audio, or (None, why not). Never raises: the phone then
        speaks with its own voice."""
        if self._tts is None:
            return None, "no_tts"
        limit = self._settings.elevenlabs_daily_char_limit
        midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            used, _ = await repo.tts_usage_since(self._sessions, midnight)
        except Exception:
            logger.exception("ElevenLabs usage could not be read: no call")
            return None, "usage_unknown"
        if used + len(text) > limit:
            timer.lap("tts")
            return None, "daily_limit"
        try:
            async with asyncio.timeout(self._settings.elevenlabs_timeout_s):
                speech = await self._tts.synthesize(text, lang)
        except TimeoutError:
            timer.lap("tts")
            return None, "timeout"
        except Exception as exc:
            logger.warning("ElevenLabs failed: %s", exc)
            timer.lap("tts")
            return None, "error"
        timer.lap("tts")
        return speech, None


def _encode_video_frame(frame: Any, quality: int = 85) -> bytes:
    """JPEG of a (blurred) live VideoFrame."""
    image = frame.to_ndarray(format="bgr24")
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return data.tobytes()
