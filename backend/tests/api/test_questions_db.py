"""Search and questions end to end against the real PostgreSQL (docker compose), with the mock
provider, a fake live stream, a fake text embedder and in-memory images. No Gemini request is
ever sent here. Skipped when the database is not reachable or not migrated to 0004.

Rows are created for this module only and removed again at the end.
"""

import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.assistant.llm.base import Answer as LlmAnswer
from app.assistant.llm.base import BlurredJpeg
from app.assistant.llm.mock import MockProvider
from app.assistant.quota import GeminiQuota, pacific_day_start
from app.assistant.service import QuestionService
from app.core.config import Settings
from app.database.models import (
    AnswerSource,
    DetectedObject,
    Frame,
    FrameEmbedding,
    OcrResult,
    PipelineEvent,
    Question,
    Session,
)
from app.main import create_app
from app.storage.s3 import ObjectNotFoundError
from app.streaming.grabber import LatestFrame
from tests.api.test_sessions import _db_reachable, _query, _run
from tests.processing.helpers import sharp_image, to_jpeg


@pytest.fixture(scope="module")
def settings() -> Settings:
    # real .env for the database; no model weights (the pipeline is not used here)
    s = Settings(models_dir="models/none", vision_provider="mock")
    if not _run(_db_reachable(s.database_url)):
        pytest.skip("PostgreSQL not reachable (docker compose up + alembic upgrade head)")
    rows = _run(_query(s.database_url, "SELECT to_regclass('public.answer_sources') AS t"))
    if rows[0]["t"] is None:
        pytest.skip("migration 0004 not applied (alembic upgrade head)")
    return s


# ------------------------------------------------------------------ fakes


def unit(seed: int) -> list[float]:
    vector = np.random.default_rng(seed).normal(size=512)
    return list(vector / np.linalg.norm(vector))


QUERY_VECTOR = unit(1)


class FakeTextEmbedder:
    model_name = "fake-text"

    def embed_text(self, text: str) -> list[float]:
        return QUERY_VECTOR


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def get_bytes(self, key: str) -> bytes:
        if key not in self.objects:
            raise ObjectNotFoundError(key)
        return self.objects[key]


class FakeStreams:
    """Only the blurred live picture may be read; reading the original fails the test."""

    def __init__(self) -> None:
        self.live: LatestFrame | None = None

    def latest_blurred_frame(self) -> LatestFrame | None:
        return self.live

    def latest_frame(self):  # pragma: no cover - must never be called
        raise AssertionError("the assistant read the UNBLURRED live frame")


@dataclass
class QuotaProvider:
    """Stands in for Gemini: quota-limited, counts the requests it receives."""

    name: str = "gemini"
    model: str | None = "fake-gemini"
    quota_limited: bool = True
    calls: list = field(default_factory=list)

    async def answer(self, question, language, frames, context):
        self.calls.append(frames)
        return LlmAnswer("I see a door.", False, self.name, self.model, requested=True)


class Counter:
    def __init__(self) -> None:
        self.sent: list[datetime] = []

    async def __call__(self, since: datetime) -> int:
        return sum(t >= since for t in self.sent)


# ------------------------------------------------------------------ data


@dataclass
class World:
    session_id: uuid.UUID
    exit_frame: uuid.UUID  # OCR "EMERGENCY EXIT", no embedding, 60 s old, a door
    meaning_frame: uuid.UUID  # no OCR, embedding = the query vector, 120 s old
    plain_frame: uuid.UUID  # nothing but its age, 10 s old
    expired_frame: uuid.UUID
    storage: FakeStorage


async def _seed(app) -> World:
    now = datetime.now(UTC)
    storage = FakeStorage()
    async with app.state.session_factory() as db, db.begin():
        session = Session(id=uuid.uuid4(), strategy="server_only")
        db.add(session)
        await db.flush()

        def frame(age_s: float, expires_in_s: float = 600) -> Frame:
            frame_id = uuid.uuid4()
            key = f"test-questions/{frame_id}.jpg"
            storage.objects[key] = to_jpeg(sharp_image(320, 180, seed=age_s))
            row = Frame(
                id=frame_id, session_id=session.id, source="server",
                captured_at=now - timedelta(seconds=age_s), bucket="frames", object_key=key,
                thumb_key=key, width=320, height=180, size_bytes=1000, blur_score=200.0,
                brightness=120.0, phash="0" * 16, faces_blurred=0,
                expires_at=now + timedelta(seconds=expires_in_s),
            )  # fmt: skip
            db.add(row)
            return row

        exit_frame, meaning, plain = frame(60), frame(120), frame(10)
        expired = frame(5, expires_in_s=-1)
        await db.flush()
        db.add(OcrResult(frame_id=exit_frame.id, text="EMERGENCY EXIT", confidence=0.93,
                         bbox={"x": 1, "y": 1, "w": 10, "h": 5}, language=None))  # fmt: skip
        db.add(DetectedObject(frame_id=exit_frame.id, label="door", confidence=0.8,
                              bbox={"x": 1, "y": 1, "w": 10, "h": 5}))  # fmt: skip
        # YOLO-World label on a keyframe (0.13.0): found by a text query
        db.add(DetectedObject(frame_id=plain.id, label="stairs", confidence=0.43,
                              bbox={"x": 1, "y": 1, "w": 10, "h": 5}, source="world"))  # fmt: skip
        db.add(FrameEmbedding(frame_id=meaning.id, model="fake", embedding=QUERY_VECTOR))
        db.add(OcrResult(frame_id=expired.id, text="EXIT", confidence=0.9,
                         bbox={"x": 1, "y": 1, "w": 10, "h": 5}, language=None))  # fmt: skip
    return World(session.id, exit_frame.id, meaning.id, plain.id, expired.id, storage)


async def _cleanup(app, world: World) -> None:
    async with app.state.session_factory() as db, db.begin():
        await db.execute(delete(Question).where(Question.session_id == world.session_id))
        await db.execute(delete(Frame).where(Frame.session_id == world.session_id))
        await db.execute(delete(Session).where(Session.id == world.session_id))


@pytest.fixture(scope="module")
def app_world(settings: Settings) -> Iterator[tuple[TestClient, World]]:
    app = create_app(settings)
    with TestClient(app) as client:
        world = client.portal.call(_seed, app)
        app.state.text_embedder = FakeTextEmbedder()
        try:
            yield client, world
        finally:
            client.portal.call(_cleanup, app, world)


def use_service(
    client: TestClient,
    world: World,
    provider,
    *,
    streams=None,
    quota=None,
    transcriber=None,
    ocr_pauser=None,
    tts=None,
):
    app = client.app
    settings = app.state.questions._settings
    service = QuestionService(
        settings, app.state.session_factory, world.storage, streams or FakeStreams(),
        FakeTextEmbedder(), provider, quota, app.state.bus, transcriber, ocr_pauser, tts,
    )  # fmt: skip
    app.state.questions = service
    return service


def ask(client: TestClient, world: World, text: str, **extra) -> dict:
    response = client.post(
        "/api/questions", json={"text": text, "session_id": str(world.session_id), **extra}
    )
    assert response.status_code == 200, response.text
    return response.json()


# ------------------------------------------------------------------ search


def test_search_ranks_by_text_meaning_and_recency_and_explains_why(app_world) -> None:
    client, world = app_world
    body = client.get(
        "/api/frames/search", params={"q": "exit", "session_id": str(world.session_id)}
    ).json()
    assert body["vector_used"] is True
    ids = [item["frame"]["id"] for item in body["items"]]
    assert ids == [str(world.exit_frame), str(world.meaning_frame), str(world.plain_frame)]
    exit_hit, meaning_hit, plain_hit = body["items"]
    assert exit_hit["score"]["text"] > 0.9 and exit_hit["matched_text"] == "EMERGENCY EXIT"
    assert exit_hit["score"]["vector"] == 0 and exit_hit["score"]["cosine"] is None
    # no OCR text at all: found by meaning
    assert meaning_hit["score"]["text"] == 0 and meaning_hit["score"]["vector"] == 1.0
    assert meaning_hit["score"]["cosine"] == pytest.approx(1.0, abs=1e-3)
    # nothing but time
    assert plain_hit["score"]["text"] == 0 and plain_hit["score"]["vector"] == 0
    assert plain_hit["score"]["recency"] > meaning_hit["score"]["recency"]
    for item in body["items"]:
        s = item["score"]
        expected = 0.4 * s["text"] + 0.4 * s["vector"] + 0.2 * s["recency"]
        assert s["total"] == pytest.approx(expected, abs=1e-3)
    assert str(world.expired_frame) not in ids  # expired: invisible


def test_search_filters_by_object_label_and_time_range(app_world) -> None:
    client, world = app_world
    session = str(world.session_id)
    doors = client.get("/api/frames/search", params={"object": "door", "session_id": session})
    assert [i["frame"]["id"] for i in doors.json()["items"]] == [str(world.exit_frame)]
    since = (datetime.now(UTC) - timedelta(seconds=90)).isoformat()
    recent = client.get("/api/frames/search", params={"from": since, "session_id": session})
    assert {i["frame"]["id"] for i in recent.json()["items"]} == {
        str(world.exit_frame),
        str(world.plain_frame),
    }


def test_search_finds_yolo_world_labels_by_text_but_not_the_pipelines_own_labels(app_world) -> None:
    client, world = app_world
    session = str(world.session_id)
    stairs = client.get("/api/frames/search", params={"q": "stairs", "session_id": session}).json()
    first = stairs["items"][0]
    assert first["frame"]["id"] == str(world.plain_frame)
    assert first["matched_text"] == "stairs" and first["score"]["text"] == 1.0
    # "door" is only a COCO-pipeline label here (source yolo): a filter, not text
    doors = client.get("/api/frames/search", params={"q": "door", "session_id": session}).json()
    assert all(item["score"]["text"] == 0 for item in doors["items"])


# ------------------------------------------------------------------ questions: now


def live_frame(age_s: float) -> LatestFrame:
    image = sharp_image(320, 180, seed=7)
    now = datetime.now(UTC)
    return LatestFrame(
        frame=av.VideoFrame.from_ndarray(image, format="bgr24"),
        received_at=now - timedelta(seconds=age_s),
        received_monotonic=time.monotonic() - age_s,
        captured_at=now - timedelta(seconds=age_s),
    )


def test_now_uses_the_blurred_live_picture(app_world) -> None:
    client, world = app_world
    streams = FakeStreams()
    streams.live = live_frame(0.5)
    provider = MockProvider()
    use_service(client, world, provider, streams=streams)
    body = ask(client, world, "What is in front of me?")
    assert body["intent"] == "now" and body["status"] == "ok" and body["language"] == "en"
    (_, _, frames, _) = provider.calls[0]
    assert len(frames) == 1 and isinstance(frames[0].image, BlurredJpeg)
    assert frames[0].kind == "live" and frames[0].image[:2] == b"\xff\xd8"
    (source,) = body["sources"]
    assert source["kind"] == "live" and source["frame_id"] is None  # never stored
    for step in ("language", "route", "frames", "model", "safety", "store", "total"):
        assert step in body["latency_ms"]


@pytest.mark.parametrize(
    ("question", "language", "expected"),
    [
        ("What is in front of me?", "en", "I don't have a current view"),
        ("Qu'est-ce qu'il y a devant moi ?", "fr", "Je n'ai pas d'image actuelle"),
    ],
)
def test_now_refuses_a_live_picture_older_than_2_s(app_world, question, language, expected):
    client, world = app_world
    streams = FakeStreams()
    streams.live = live_frame(2.5)
    provider = MockProvider()
    use_service(client, world, provider, streams=streams)
    body = ask(client, world, question)
    assert body["status"] == "no_live_frame" and body["language"] == language
    assert body["answer"].startswith(expected) and body["uncertain"] is True
    assert provider.calls == []  # no model call


# ------------------------------------------------------------------ questions: past


def test_past_uses_the_top_stored_frames_and_records_them(app_world) -> None:
    client, world = app_world
    provider = MockProvider()
    use_service(client, world, provider)
    body = ask(client, world, "What was written on the exit earlier?")
    assert body["intent"] == "past" and body["route_keyword"] == "earlier"
    (_, _, frames, _) = provider.calls[0]
    assert 1 <= len(frames) <= 5
    assert all(isinstance(f.image, BlurredJpeg) and f.kind == "stored" for f in frames)
    by_id = {f.frame_id: f for f in frames}
    exit_frame = by_id[world.exit_frame]
    assert (
        bytes(exit_frame.image) == world.storage.objects[f"test-questions/{world.exit_frame}.jpg"]
    )
    assert [t.text for t in exit_frame.texts] == ["EMERGENCY EXIT"] and exit_frame.labels == (
        "door",
    )
    ranks = [s["rank"] for s in body["sources"]]
    assert ranks == sorted(ranks) and ranks[0] == 1
    assert all(s["score_parts"]["total"] == s["score"] for s in body["sources"])
    assert "EMERGENCY EXIT" in body["answer"]
    for step in ("embed", "search", "frames", "model"):
        assert step in body["latency_ms"]


def test_answers_go_through_the_safety_filter(app_world) -> None:
    client, world = app_world
    use_service(client, world, MockProvider(reply="The hallway is safe. There is a door."))
    body = ask(client, world, "What did I pass before?")
    assert body["answer"] == "There is a door." and body["safety_rewritten"] is True
    history = client.get("/api/questions/history", params={"limit": 50}).json()["items"]
    item = next(i for i in history if i["question_id"] == body["question_id"])
    assert item["answer"] == "There is a door."


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What was written earlier?", "I can't answer right now."),
        ("Qu'est-ce qui était écrit tout à l'heure ?", "Je ne peux pas répondre pour le moment."),
    ],
)
def test_a_provider_error_gives_an_honest_answer_in_the_questions_language(
    app_world, question, expected
) -> None:
    client, world = app_world
    use_service(client, world, MockProvider(fail="timeout"))
    body = ask(client, world, question)
    assert body["status"] == "provider_error" and body["answer"] == expected


def test_no_readable_frame_gives_not_sure(app_world) -> None:
    client, world = app_world
    service = use_service(client, world, MockProvider())
    service._storage = FakeStorage()
    body = ask(client, world, "What did the sign say before?")
    assert body["status"] == "no_evidence" and body["answer"].startswith("I'm not sure")


# ------------------------------------------------------------------ Gemini quota


def test_quota_refuses_before_calling_the_provider(app_world) -> None:
    client, world = app_world
    provider, counter = QuotaProvider(), Counter()
    quota = GeminiQuota(per_minute=2, per_day=500, count_since=counter)
    use_service(client, world, provider, quota=quota)
    before = client.get("/api/system/status").json()["gemini_requests_today"]
    for _ in range(2):
        body = ask(client, world, "What did I pass earlier?")
        assert body["status"] == "ok" and body["provider"] == "gemini"
        counter.sent.append(datetime.now(UTC))
    refused = ask(client, world, "Qu'y avait-il avant ?")
    assert refused["status"] == "rate_limited" and refused["answer"].startswith("Je ne peux pas")
    assert len(provider.calls) == 2  # the third question never reached the provider
    # /api/system/status counts the requests that were sent (read from the database)
    after = client.get("/api/system/status").json()["gemini_requests_today"]
    assert after == before + 2


def test_daily_limit_refuses_with_an_honest_message(app_world) -> None:
    client, world = app_world
    provider, counter = QuotaProvider(), Counter()
    # inside today's quota day (midnight Pacific): 5 minutes back could fall on yesterday
    now = datetime.now(UTC)
    counter.sent = [max(pacific_day_start(now), now - timedelta(minutes=5))] * 3
    use_service(client, world, provider, quota=GeminiQuota(15, 3, counter))
    body = ask(client, world, "What was there before?")
    assert body["status"] == "daily_limit" and "daily limit" in body["answer"]
    assert provider.calls == []


# ------------------------------------------------------------------ storage and retention


def test_history_keeps_answers_and_sources_after_the_frame_is_deleted(app_world) -> None:
    client, world = app_world
    use_service(client, world, MockProvider())
    body = ask(client, world, "What was written on the exit earlier?")
    source = next(s for s in body["sources"] if s["frame_id"] == str(world.exit_frame))

    async def delete_exit_frame() -> None:  # what retention does: the frame row goes away
        async with client.app.state.session_factory() as db, db.begin():
            await db.execute(delete(Frame).where(Frame.id == world.exit_frame))

    client.portal.call(delete_exit_frame)

    async def kept_sources() -> list[AnswerSource]:
        async with client.app.state.session_factory() as db:
            rows = await db.scalars(
                select(AnswerSource).where(AnswerSource.answer_id == uuid.UUID(body["answer_id"]))
            )
            return list(rows)

    rows = client.portal.call(kept_sources)
    assert len(rows) == len(body["sources"])
    row = next(r for r in rows if r.rank == source["rank"])
    assert row.frame_id is None and row.score == source["score"]  # rank and score kept
    item = next(
        i
        for i in client.get("/api/questions/history", params={"limit": 50}).json()["items"]
        if i["answer_id"] == body["answer_id"]
    )
    kept = next(s for s in item["sources"] if s["rank"] == source["rank"])
    assert (
        kept["frame_id"] is None and kept["thumb_url"] is None and kept["score"] == source["score"]
    )


def test_unknown_session_and_bad_input_are_rejected(app_world) -> None:
    client, world = app_world
    use_service(client, world, MockProvider())
    missing = client.post("/api/questions", json={"text": "hi", "session_id": str(uuid.uuid4())})
    assert missing.status_code == 404
    assert client.post("/api/questions", json={"text": ""}).status_code == 422
    assert client.post("/api/questions", json={"text": "x" * 501}).status_code == 422


def test_rows_are_written(app_world) -> None:
    client, world = app_world

    async def count() -> int:
        async with client.app.state.session_factory() as db:
            rows = await db.scalars(select(Question).where(Question.session_id == world.session_id))
            return len(list(rows))

    assert client.portal.call(count) >= 1


class Pauser:
    def __init__(self) -> None:
        self.depth = 0
        self.seen_while_answering: list[int] = []

    def pause(self) -> None:
        self.depth += 1

    def resume(self) -> None:
        self.depth -= 1


def test_ocr_is_paused_from_the_question_until_the_answer(app_world) -> None:
    client, world = app_world
    pauser = Pauser()

    class Watching(MockProvider):
        async def answer(self, question, language, frames, context):
            pauser.seen_while_answering.append(pauser.depth)
            return await super().answer(question, language, frames, context)

    use_service(client, world, Watching(), ocr_pauser=pauser)
    assert ask(client, world, "What was written on the exit earlier?")["status"] == "ok"
    assert pauser.seen_while_answering == [1] and pauser.depth == 0
    # also when the request fails
    assert client.post("/api/questions", json={"text": ""}).status_code == 422
    assert pauser.depth == 0


def test_history_shows_the_age_the_picture_had_when_it_was_used(app_world) -> None:
    client, world = app_world
    streams = FakeStreams()
    streams.live = live_frame(0.5)
    use_service(client, world, MockProvider(), streams=streams)
    body = ask(client, world, "What is in front of me?")
    (answered,) = body["sources"]
    history = client.get("/api/questions/history", params={"limit": 50}).json()["items"]
    (shown,) = next(i for i in history if i["question_id"] == body["question_id"])["sources"]
    # the live picture is taken after the question time (speech-to-text runs in between):
    # the history must show its age when used, never a negative one
    assert shown["age_s"] == round(answered["age_s"], 1) and 0 <= shown["age_s"] <= 2
    assert shown["score_parts"]["age_s"] == answered["age_s"]


def test_older_rows_without_a_recorded_age_never_show_a_negative_one() -> None:
    from datetime import UTC, datetime, timedelta

    from app.api.questions import _source_age

    asked = datetime(2026, 11, 25, 9, 56, 6, tzinfo=UTC)
    assert _source_age(None, asked + timedelta(seconds=0.95), asked) == 0.0  # was "-1 s ago"
    assert _source_age({"text": 1.0}, asked - timedelta(seconds=90), asked) == 90.0
    assert _source_age({"age_s": 0.42}, asked + timedelta(seconds=1), asked) == 0.4
    assert _source_age(None, None, asked) is None


# ------------------------------------------------------------------ one retry, only after a 503


@dataclass
class ScriptedGemini:
    """Quota-limited like Gemini; returns the scripted error codes in order, then answers."""

    errors: list[str] = field(default_factory=list)
    name: str = "gemini"
    model: str | None = "fake-gemini"
    quota_limited: bool = True
    calls: list = field(default_factory=list)

    async def answer(self, question, language, frames, context, timeout_s=None):
        self.calls.append(timeout_s)
        if len(self.calls) <= len(self.errors):
            error = self.errors[len(self.calls) - 1]
            return LlmAnswer("", True, self.name, self.model, ok=False, error=error, requested=True)
        return LlmAnswer("I see a door.", False, self.name, self.model, requested=True)


def retry_service(client, world, provider, *, timeout_s=12.0, per_minute=15):
    counter = Counter()
    service = use_service(client, world, provider, quota=GeminiQuota(per_minute, 500, counter))
    service._settings = service._settings.model_copy(
        update={"gemini_retry_delay_s": 0.01, "gemini_timeout_s": timeout_s}
    )
    return service


def test_a_503_is_retried_once_and_both_requests_are_counted(app_world) -> None:
    client, world = app_world
    provider = ScriptedGemini(errors=["http_503"])
    retry_service(client, world, provider)
    before = client.get("/api/system/status").json()["gemini_requests_today"]
    body = ask(client, world, "What did I pass earlier?")
    assert body["status"] == "ok" and body["answer"] == "I see a door."
    assert len(provider.calls) == 2 and body["provider_requests"] == 2
    assert provider.calls[0] is None and 0 < provider.calls[1] < 12  # only the time left
    assert "retry_wait" in body["latency_ms"] and "model_retry" in body["latency_ms"]
    after = client.get("/api/system/status").json()["gemini_requests_today"]
    assert after == before + 2  # the retry counts against the daily quota
    history = client.get("/api/questions/history", params={"limit": 50}).json()["items"]
    stored = next(i for i in history if i["question_id"] == body["question_id"])
    assert stored["provider_requests"] == 2


def test_never_a_third_request(app_world) -> None:
    client, world = app_world
    provider = ScriptedGemini(errors=["http_503", "http_503"])
    retry_service(client, world, provider)
    body = ask(client, world, "What did I pass earlier?")
    assert body["status"] == "provider_error" and body["answer"] == "I can't answer right now."
    assert len(provider.calls) == 2 and body["provider_requests"] == 2


@pytest.mark.parametrize("error", ["rate_limited", "timeout", "http_500", "bad_reply"])
def test_only_a_503_is_retried_never_a_429_or_another_error(app_world, error) -> None:
    client, world = app_world
    provider = ScriptedGemini(errors=[error])
    retry_service(client, world, provider)
    body = ask(client, world, "What did I pass earlier?")
    assert body["status"] == "provider_error" and len(provider.calls) == 1
    assert body["provider_requests"] == 1


def test_no_retry_without_enough_time_left(app_world) -> None:
    client, world = app_world
    provider = ScriptedGemini(errors=["http_503"])
    retry_service(client, world, provider, timeout_s=3.0)  # 3 - 0.01 left < 3 s minimum
    body = ask(client, world, "What did I pass earlier?")
    assert body["status"] == "provider_error" and len(provider.calls) == 1


def test_no_retry_when_the_quota_is_used_up(app_world) -> None:
    client, world = app_world
    provider = ScriptedGemini(errors=["http_503"])
    retry_service(client, world, provider, per_minute=1)  # the first request used the minute
    body = ask(client, world, "What did I pass earlier?")
    assert body["status"] == "provider_error" and len(provider.calls) == 1


def test_the_retry_can_be_switched_off(app_world) -> None:
    client, world = app_world
    provider = ScriptedGemini(errors=["http_503"])
    service = retry_service(client, world, provider)
    service._settings = service._settings.model_copy(update={"gemini_retry_on_503": False})
    assert ask(client, world, "What did I pass earlier?")["status"] == "provider_error"
    assert len(provider.calls) == 1


# ------------------------------------------------------------------ repeat the last answer (0.8.1)


def test_repeat_says_the_last_answer_again_without_a_model_call(app_world) -> None:
    client, world = app_world
    use_service(client, world, MockProvider(reply="There is a closed wooden door."))
    first = ask(client, world, "What did I pass earlier?")
    provider = QuotaProvider()
    counter = Counter()
    use_service(client, world, provider, quota=GeminiQuota(15, 500, counter))
    before = client.get("/api/system/status").json()["gemini_requests_today"]
    body = ask(client, world, "I couldn't hear the answer, can you repeat it?")
    assert body["intent"] == "repeat" and body["route_keyword"] == "couldn't hear"
    assert body["status"] == "repeated" and body["answer"] == first["answer"]
    assert body["sources"] == [] and body["provider_requests"] == 0
    assert provider.calls == []  # no Gemini request
    assert client.get("/api/system/status").json()["gemini_requests_today"] == before
    history = client.get("/api/questions/history", params={"limit": 50}).json()["items"]
    stored = next(i for i in history if i["question_id"] == body["question_id"])
    assert stored["intent"] == "repeat" and stored["answer"] == first["answer"]


def test_repeat_keeps_the_language_of_the_answer_it_repeats(app_world) -> None:
    client, world = app_world
    use_service(client, world, MockProvider(fail="timeout"))
    first = ask(client, world, "Qu'est-ce qui était écrit tout à l'heure ?")
    assert first["answer"] == "Je ne peux pas répondre pour le moment."
    use_service(client, world, QuotaProvider())
    body = ask(client, world, "Say it again")
    assert body["answer"] == first["answer"] and body["language"] == "fr"


async def _new_session(app) -> uuid.UUID:
    async with app.state.session_factory() as db, db.begin():
        session = Session(id=uuid.uuid4(), strategy="server_only")
        db.add(session)
    return session.id


async def _drop_session(app, session_id: uuid.UUID) -> None:
    async with app.state.session_factory() as db, db.begin():
        await db.execute(delete(Question).where(Question.session_id == session_id))
        await db.execute(delete(Session).where(Session.id == session_id))


def test_repeat_with_nothing_said_yet_in_this_session(app_world) -> None:
    client, world = app_world
    provider = QuotaProvider()
    use_service(client, world, provider)
    session_id = client.portal.call(_new_session, client.app)
    try:
        response = client.post(
            "/api/questions", json={"text": "Répète s'il te plaît", "session_id": str(session_id)}
        )
        body = response.json()
        assert body["status"] == "nothing_to_repeat" and body["intent"] == "repeat"
        assert body["answer"] == "Je n'ai encore rien répondu. Posez votre question."
        assert provider.calls == []
    finally:
        client.portal.call(_drop_session, client.app, session_id)


# ------------------------------------------------------------------ faces blurred today (0.9.0)


async def _add_blur_events(app, session_id: uuid.UUID, at: datetime) -> None:
    async with app.state.session_factory() as db, db.begin():
        for step, detail in (("blur", {"regions": 2}), ("recheck", {"regions_added": 1})):
            db.add(PipelineEvent(session_id=session_id, step=step, strategy="server_only",
                                 kept=True, detail=detail, created_at=at))  # fmt: skip


def test_status_counts_the_regions_blurred_today_even_after_retention(app_world) -> None:
    client, world = app_world
    before = client.get("/api/system/status").json()["faces_blurred_today"]
    yesterday = datetime.now(UTC) - timedelta(days=2)
    client.portal.call(_add_blur_events, client.app, world.session_id, yesterday)
    assert client.get("/api/system/status").json()["faces_blurred_today"] == before
    client.portal.call(_add_blur_events, client.app, world.session_id, datetime.now(UTC))
    # blur regions + re-check regions; no frame row is needed (frame_id is NULL after retention)
    assert client.get("/api/system/status").json()["faces_blurred_today"] == before + 3


# ------------------------------------------------------------------ SOS alerts (0.9.0)


def test_sos_names_the_newest_stored_frame_and_stays_until_seen(app_world) -> None:
    client, world = app_world
    raised = client.post("/api/sos", json={"session_id": str(world.session_id)})
    assert raised.status_code == 201
    alert = raised.json()
    # the newest visible stored frame (already face-blurred) is the plain one, 10 s old
    assert alert["frame_id"] == str(world.plain_frame) and alert["frame_age_s"] >= 10
    assert alert["id"] in [a["id"] for a in client.get("/api/sos").json()["items"]]
    assert client.post(f"/api/sos/{alert['id']}/seen").json()["seen_at"] is not None
    assert alert["id"] not in [a["id"] for a in client.get("/api/sos").json()["items"]]
    assert client.post("/api/sos/unknown/seen").status_code == 404
    assert client.post("/api/sos", json={"session_id": str(uuid.uuid4())}).status_code == 404


# ------------------------------------------------------------------ ElevenLabs voice (0.9.1)


def tts_service(client, world, tts, **settings_update):
    service = use_service(client, world, MockProvider(reply="The wooden door is closed."), tts=tts)
    service._settings = service._settings.model_copy(update=settings_update)
    return service


def test_the_answer_comes_back_as_elevenlabs_audio_and_is_counted(app_world) -> None:
    import base64

    from app.assistant.tts import MockTts

    client, world = app_world
    tts = MockTts()
    tts_service(client, world, tts, elevenlabs_daily_char_limit=1_000_000)
    before = client.get("/api/system/status").json()["elevenlabs_chars_today"]
    body = ask(client, world, "What did I pass earlier?", tts=True)
    assert body["voice"] == "elevenlabs" and body["voice_note"] is None
    assert (
        base64.b64decode(body["audio_base64"]).startswith(b"ID3")
        and body["audio_mime"] == "audio/mpeg"
    )
    assert tts.calls == [(body["answer"], "en")]  # the filtered answer, in its language
    assert "tts" in body["latency_ms"]
    after = client.get("/api/system/status").json()["elevenlabs_chars_today"]
    assert after == before + len(body["answer"])
    history = client.get("/api/questions/history", params={"limit": 50}).json()["items"]
    stored = next(i for i in history if i["question_id"] == body["question_id"])
    assert stored["voice"] == "elevenlabs" and stored["tts_bytes"] == len(
        base64.b64decode(body["audio_base64"])
    )
    assert stored.get("audio_base64") is None  # the audio itself is never stored


def test_no_audio_unless_asked_for(app_world) -> None:
    from app.assistant.tts import MockTts

    client, world = app_world
    tts = MockTts()
    tts_service(client, world, tts, elevenlabs_daily_char_limit=1_000_000)
    body = ask(client, world, "What did I pass earlier?")  # the dashboard's text questions
    assert body["voice"] == "device" and body["audio_base64"] is None and tts.calls == []


@pytest.mark.parametrize(
    ("tts_kwargs", "update", "note"),
    [
        ({"fail": "boom"}, {}, "error"),
        ({"delay_s": 0.5}, {"elevenlabs_timeout_s": 0.05}, "timeout"),
        ({}, {"elevenlabs_daily_char_limit": 5}, "daily_limit"),
    ],
)
def test_without_elevenlabs_audio_the_answer_is_still_given(
    app_world, tts_kwargs, update, note
) -> None:
    from app.assistant.tts import MockTts

    client, world = app_world
    tts = MockTts(**tts_kwargs)
    tts_service(client, world, tts, **{"elevenlabs_daily_char_limit": 1_000_000, **update})
    body = ask(client, world, "What did I pass earlier?", tts=True)
    assert body["status"] == "ok" and body["answer"] == "The wooden door is closed."
    assert body["voice"] == "device" and body["voice_note"] == note and body["audio_base64"] is None
    if note == "daily_limit":
        assert tts.calls == []  # refused BEFORE calling ElevenLabs
