"""Voice questions end to end (real PostgreSQL, fake Whisper, mock provider): multipart upload,
language given or detected, "I didn't catch that" without a model call, limits, phone timings.
Uses the fixtures of test_questions_db.py; skipped like it when the database is not there."""

from dataclasses import dataclass, field

import pytest

from app.assistant.llm.mock import MockProvider
from app.assistant.stt import AudioError, Transcript
from tests.api.test_questions_db import app_world, settings, use_service  # noqa: F401

AUDIO = b"\x00\x00\x00\x18ftypM4A fake m4a bytes"


@dataclass
class FakeTranscriber:
    text: str = "What was written on the exit earlier?"
    detected: str = "en"
    avg_logprob: float = -0.2
    no_speech_prob: float = 0.05
    fail: bool = False
    model_name: str = "fake-whisper"
    calls: list = field(default_factory=list)

    def transcribe(self, audio: bytes, language: str | None) -> Transcript:
        self.calls.append((audio, language))
        if self.fail:
            raise AudioError("audio could not be decoded: InvalidDataError")
        return Transcript(
            text=self.text,
            language=language or self.detected,
            language_probability=None if language else 0.97,
            language_given=language is not None,
            avg_logprob=self.avg_logprob,
            no_speech_prob=self.no_speech_prob,
            audio_s=2.1,
            decode_ms=12.0,
            transcribe_ms=850.0,
        )


def post_voice(client, world, data: bytes = AUDIO, **fields):
    form = {"session_id": str(world.session_id), **fields}
    return client.post("/api/questions", data=form, files={"audio": ("q.m4a", data, "audio/mp4")})


def test_voice_question_is_transcribed_then_answered(app_world) -> None:  # noqa: F811
    client, world = app_world
    whisper, provider = FakeTranscriber(), MockProvider()
    use_service(client, world, provider, transcriber=whisper)
    response = post_voice(client, world, lang="en")
    assert response.status_code == 200, response.text
    body = response.json()
    assert whisper.calls == [(AUDIO, "en")]  # the app's language is passed to Whisper
    assert body["input"] == "voice" and body["question"] == "What was written on the exit earlier?"
    assert body["intent"] == "past" and body["status"] == "ok" and len(provider.calls) == 1
    assert body["stt"]["language_given"] is True and body["stt"]["model"] == "fake-whisper"
    for step in ("upload_read", "stt_decode", "stt", "search", "model", "safety", "total"):
        assert step in body["latency_ms"]
    # decode time comes from Whisper, capped by the measured wall time (a fake is instant)
    assert 0 <= body["latency_ms"]["stt_decode"] <= 12.0
    history = client.get("/api/questions/history", params={"limit": 50}).json()["items"]
    stored = next(i for i in history if i["question_id"] == body["question_id"])
    assert stored["input"] == "voice" and stored["stt"]["avg_logprob"] == -0.2


def test_detected_language_chooses_the_answer_language(app_world) -> None:  # noqa: F811
    client, world = app_world
    whisper = FakeTranscriber(text="Qu'est-ce qu'il y a devant moi ?", detected="fr")
    use_service(client, world, MockProvider(), transcriber=whisper)
    body = post_voice(client, world).json()  # no lang: Whisper detects
    assert whisper.calls[0][1] is None
    assert body["language"] == "fr" and body["stt"]["language_given"] is False
    assert body["stt"]["language_probability"] == 0.97
    assert body["answer"] == "Je n'ai pas d'image actuelle de la caméra pour le moment."


@pytest.mark.parametrize(
    ("whisper", "app_lang", "expected"),
    [
        (FakeTranscriber(text=""), "en", "I didn't catch that. Please ask again."),
        (FakeTranscriber(avg_logprob=-1.6), "en", "I didn't catch that. Please ask again."),
        (FakeTranscriber(no_speech_prob=0.9), "fr", "Je n'ai pas compris. Pouvez-vous répéter ?"),
    ],
)
def test_empty_or_unsure_transcript_is_not_sent_to_the_model(
    app_world,  # noqa: F811
    whisper,
    app_lang,
    expected,
) -> None:
    client, world = app_world
    provider = MockProvider()
    whisper.calls.clear()
    use_service(client, world, provider, transcriber=whisper)
    body = post_voice(client, world, app_lang=app_lang).json()
    assert body["status"] == "not_understood" and body["intent"] == "none"
    assert body["answer"] == expected and body["language"] == app_lang
    assert provider.calls == [] and body["sources"] == []


def test_voice_limits_and_errors(app_world) -> None:  # noqa: F811
    client, world = app_world
    use_service(client, world, MockProvider(), transcriber=FakeTranscriber())
    too_big = b"x" * (client.app.state.questions._settings.question_max_audio_bytes + 1)
    assert post_voice(client, world, data=too_big).status_code == 413
    no_audio = client.post("/api/questions", data={"lang": "en"}, files={"x": ("a", b"1")})
    assert no_audio.status_code == 422
    assert post_voice(client, world, lang="de").status_code == 422
    use_service(client, world, MockProvider(), transcriber=FakeTranscriber(fail=True))
    bad = post_voice(client, world)
    assert bad.status_code == 422 and "could not be decoded" in bad.json()["detail"]
    use_service(client, world, MockProvider(), transcriber=None)
    assert post_voice(client, world).status_code == 503


def test_phone_timings_are_stored_with_the_answer(app_world) -> None:  # noqa: F811
    client, world = app_world
    use_service(client, world, MockProvider(), transcriber=FakeTranscriber())
    body = post_voice(client, world, lang="en").json()
    timings = {
        "stop_to_file_ms": 85,
        "upload_ms": 1900,
        "response_to_speech_ms": 140,
        "speech_ms": 2600,
        "stop_to_speech_ms": 2125,
        "audio_bytes": 9500,
    }
    url = f"/api/questions/{body['answer_id']}/timings"
    assert client.post(url, json=timings).status_code == 204
    history = client.get("/api/questions/history", params={"limit": 50}).json()["items"]
    stored = next(i for i in history if i["answer_id"] == body["answer_id"])
    assert stored["client_latency_ms"] == timings
    assert client.post(url, json={"oops": 1}).status_code == 422
    missing = "/api/questions/00000000-0000-0000-0000-000000000000/timings"
    assert client.post(missing, json={"upload_ms": 1}).status_code == 404


def test_the_phone_playback_log_is_stored_and_checked(app_world) -> None:  # noqa: F811
    """0.13.4: why the answer stopped, the player's length / position, the warnings' outcomes."""
    client, world = app_world
    use_service(client, world, MockProvider(), transcriber=FakeTranscriber())
    body = post_voice(client, world, lang="en").json()
    log = {
        "speech_ms": 6500,
        "speech_end": "ios-ended",
        "audio_s": 8.9,
        "audio_position_s": 6.4,
        "ios_paused": True,
        "warnings": [
            {"text": "Chair ahead.", "outcome": "spoken", "ago_s": 12.4},
            {"text": "Door ahead.", "outcome": "dropped-old", "ago_s": 10.1},
        ],
    }
    url = f"/api/questions/{body['answer_id']}/timings"
    assert client.post(url, json=log).status_code == 204
    history = client.get("/api/questions/history", params={"limit": 50}).json()["items"]
    stored = next(i for i in history if i["answer_id"] == body["answer_id"])
    assert stored["client_latency_ms"] == log
    assert client.post(url, json={"speech_end": "exploded"}).status_code == 422
    bad_warning = {"warnings": [{"text": "x", "outcome": "spoken", "ago_s": 1, "extra": 1}]}
    assert client.post(url, json=bad_warning).status_code == 422
