"""Whisper hint phrases (0.8.1): passed as faster-whisper `hotwords`, in the question's language,
detected first when it is not given (mixed hints made Whisper write English in French).
No model is loaded here."""

from types import SimpleNamespace

from app.assistant.stt import WhisperTranscriber
from app.core.config import Settings


class FakeWhisper:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def detect_language(self, samples, **kwargs):
        self.calls.append({"detect": True})
        return "en", 0.97, [("en", 0.97), ("fr", 0.02)]

    def transcribe(self, samples, **kwargs):
        self.calls.append(kwargs)
        segment = SimpleNamespace(text=" Can I pass?", start=0.0, end=1.0, avg_logprob=-0.2,
                                  no_speech_prob=0.01)  # fmt: skip
        return iter([segment]), SimpleNamespace(language="en", language_probability=0.99)


def transcriber(hints: dict[str, str]) -> tuple[WhisperTranscriber, FakeWhisper]:
    whisper = FakeWhisper()
    t = WhisperTranscriber.__new__(WhisperTranscriber)  # no model files needed
    t._model, t._beam_size = whisper, 1
    t.model_name, t._arabic, t.arabic_model_name = "fake", None, None
    t._hints = {lang: text.strip() for lang, text in hints.items() if text.strip()}
    return t, whisper


def test_hints_only_in_the_questions_language() -> None:
    t, whisper = transcriber({"en": "Can I pass?", "fr": "Je peux passer ?"})
    t._run([], "en")
    t._run([], "fr")
    t._run([], None)
    assert [call["hotwords"] for call in whisper.calls] == ["Can I pass?", "Je peux passer ?", None]


def test_unknown_language_is_detected_first_then_transcribed_with_its_hints(monkeypatch) -> None:
    import threading

    import numpy as np

    from app.assistant import stt

    t, whisper = transcriber({"en": "Can I pass?", "fr": "Je peux passer ?"})
    t._lock, t._max_audio_s = threading.Lock(), 30
    monkeypatch.setattr(stt, "decode_audio", lambda data, max_s: np.zeros(16_000, np.float32))
    result = t.transcribe(b"audio", None)
    assert whisper.calls[0] == {"detect": True}
    assert whisper.calls[1]["language"] == "en" and whisper.calls[1]["hotwords"] == "Can I pass?"
    assert result.language == "en" and result.language_probability == 0.97
    assert not result.language_given


def test_empty_hints_send_nothing() -> None:
    t, whisper = transcriber({"en": "", "fr": "  "})
    t._run([], "en")
    t._run([], None)
    assert [call["hotwords"] for call in whisper.calls] == [None, None]


def test_default_hints_cover_the_misheard_words_and_keep_press() -> None:
    settings = Settings(_env_file=None)
    for word in ("pass", "press", "door", "written", "key", "repeat"):
        assert word in settings.stt_hints_en.lower()
    assert "passer" in settings.stt_hints_fr and "répéter" in settings.stt_hints_fr
