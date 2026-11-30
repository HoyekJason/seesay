"""Arabic (0.12.0): language detection, keyword routing, the safety filter, answers in Modern
Standard Arabic, and Arabic speech on its own model. No model is loaded here."""

import asyncio
import threading
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pytest

from app.assistant import stt
from app.assistant.language import detect_language, normalise
from app.assistant.llm.base import BlurredJpeg, Context, Evidence, TextLine
from app.assistant.llm.mock import MockProvider
from app.assistant.prompts import FIXED, NOT_SURE, age_text, fixed, system_instruction
from app.assistant.router import route
from app.assistant.safety import FALLBACK, claims_safety, filter_answer
from app.assistant.stt import WhisperTranscriber

# ------------------------------------------------------------------ language and routing


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("ما الذي أمامي؟", "ar"),
        ("شو في قدامي؟", "ar"),
        ("ماذا كُتب على لافتة EXIT؟", "ar"),  # an English word inside an Arabic question
        ("What does مخرج mean?", "en"),  # mostly Latin
        ("Qu'est-ce qu'il y a devant moi ?", "fr"),
    ],
)
def test_arabic_script_means_arabic(text: str, language: str) -> None:
    assert detect_language(text) == language


def test_normalise_removes_short_vowels_and_unifies_alef() -> None:
    assert normalise("سابقاً") == "سابقا"
    assert normalise("أعِدْ") == "اعد"
    assert normalise("مرّة أخرى") == "مرة اخري"


@pytest.mark.parametrize(
    ("text", "intent", "keyword"),
    [
        ("ما الذي أمامي؟", "now", None),
        ("شو في قدامي هلق؟", "now", None),
        ("ماذا كان مكتوبًا على الباب الذي مررت به؟", "past", "الذي مررت"),
        ("شو كان مكتوب عالحيط قبل شوي؟", "past", "قبل شوي"),
        ("هل رأيت كرسيًا سابقًا؟", "past", "سابقا"),
        ("ماذا رأيت في وقت سابق؟", "past", "في وقت سابق"),
        ("شو كان عالباب اللي مرقت فيه؟", "past", "اللي مرقت"),
        ("وقبل ذلك؟", "past", "قبل"),  # with the و prefix
        ("أعِد من فضلك", "repeat", "اعد"),
        ("كرّر الجواب", "repeat", "كرر"),
        ("لم أسمع", "repeat", "لم اسمع"),
        ("شو قلت؟", "repeat", "شو قلت"),
        ("ماذا كُتب على لافتة عيد الميلاد؟", "now", None),  # عيد = holiday, not "repeat"
        ("أعد ما كان مكتوبًا قبل قليل", "past", "قبل قليل"),  # past wins over repeat
    ],
)
def test_arabic_routing(text: str, intent: str, keyword: str | None) -> None:
    decided = route(text)
    assert (decided.intent, decided.keyword) == (intent, keyword)


# ------------------------------------------------------------------ safety filter


@pytest.mark.parametrize(
    "text",
    [
        "الطريق آمن.",
        "الطريق آمِنٌ.",  # vowelled
        "يمكنك العبور بأمان.",
        "المكان مأمون.",
        "يمكنك المرور بلا خطر.",
        "تستطيع العبور دون أي خطر.",
        "لا خطر عليك هنا.",
        "هذا المكان الآمـن.",  # with a tatweel
    ],
)
def test_arabic_safety_claims_are_removed(text: str) -> None:
    assert claims_safety(text)
    result = filter_answer(text, "ar")
    assert result.rewritten and result.text == FALLBACK["ar"]


@pytest.mark.parametrize(
    "text",
    [
        "لست متأكدًا من وجود لافتة.",
        "الطريق غير آمن.",
        "الطريق ليس آمنًا.",
        "أمامك باب زجاجي مكتوب عليه Database.",
        "شخص أمامك.",  # أمام (in front of) is not أمان (safety)
        "هناك خطر: درج أمامك.",
    ],
)
def test_arabic_warnings_and_uncertainty_are_kept(text: str) -> None:
    assert not claims_safety(text)
    assert filter_answer(text, "ar").text == text


def test_every_fixed_arabic_sentence_passes_the_filter() -> None:
    assert not claims_safety(FALLBACK["ar"])
    assert not claims_safety(NOT_SURE["ar"])
    for key, sentences in FIXED.items():
        assert "ar" in sentences, key
        text = fixed(key, "ar", minutes=30)
        assert detect_language(text) == "ar"
        assert not claims_safety(text), key


# ------------------------------------------------------------------ answers


def test_the_model_is_told_to_answer_in_modern_standard_arabic() -> None:
    instruction = system_instruction("ar")
    assert "Modern Standard Arabic" in instruction
    assert "لست متأكدًا" in instruction


@pytest.mark.parametrize(
    ("seconds", "said"),
    [
        (1, "منذ ثانية واحدة"),
        (2, "منذ ثانيتين"),
        (5, "منذ 5 ثوانٍ"),
        (40, "منذ 40 ثانية"),
        (120, "منذ حوالي دقيقتين"),
        (300, "منذ حوالي 5 دقائق"),
        (1200, "منذ حوالي 20 دقيقة"),
    ],
)
def test_arabic_age(seconds: int, said: str) -> None:
    assert age_text(seconds, "ar") == said


def test_mock_answers_in_arabic() -> None:
    now = datetime.now(UTC)
    frame = Evidence(
        image=BlurredJpeg.from_live_blurred(b"x"),
        kind="stored",
        captured_at=now,
        age_s=120,
        texts=(TextLine("EXIT", 0.9),),
    )
    answer = asyncio.run(MockProvider().answer("ماذا كتب؟", "ar", [frame], Context("past", False)))
    assert answer.text == 'النص المكتوب هو "EXIT" (منذ حوالي دقيقتين).'
    weak = asyncio.run(MockProvider().answer("ماذا كتب؟", "ar", [frame], Context("past", True)))
    assert weak.text.startswith("لست متأكدًا.")


# ------------------------------------------------------------------ speech


class FakeModel:
    def __init__(self, name: str, detected: str = "ar") -> None:
        self.name, self.detected, self.calls = name, detected, []

    def detect_language(self, samples, **kwargs):
        self.calls.append("detect")
        return self.detected, 0.9, [(self.detected, 0.9)]

    def transcribe(self, samples, **kwargs):
        self.calls.append(kwargs["language"])
        segment = SimpleNamespace(
            text=" نص", start=0.0, end=1.0, avg_logprob=-0.2, no_speech_prob=0.0
        )
        return iter([segment]), SimpleNamespace(language=kwargs["language"])


def transcriber(base: FakeModel, arabic: FakeModel | None, monkeypatch) -> WhisperTranscriber:
    monkeypatch.setattr(stt, "decode_audio", lambda data, max_s: np.zeros(16_000, np.float32))
    t = WhisperTranscriber.__new__(WhisperTranscriber)  # no model files needed
    t._model, t._arabic, t._beam_size, t._hints = base, arabic, 1, {}
    t.model_name, t.arabic_model_name = (
        "base",
        "whisper-small-arabic-dialectal-ct2" if arabic else None,
    )
    t._lock, t._max_audio_s = threading.Lock(), 30
    return t


def test_arabic_goes_to_the_arabic_model_and_english_stays_on_base(monkeypatch) -> None:
    base, arabic = FakeModel("base"), FakeModel("arabic")
    t = transcriber(base, arabic, monkeypatch)
    given = t.transcribe(b"audio", "ar")
    assert given.language == "ar" and given.model == "whisper-small-arabic-dialectal-ct2"
    assert arabic.calls == ["ar"] and base.calls == []
    english = t.transcribe(b"audio", "en")
    assert english.model == "base" and base.calls == ["en"]


def test_detected_arabic_is_transcribed_by_the_arabic_model(monkeypatch) -> None:
    base, arabic = FakeModel("base", detected="ar"), FakeModel("arabic")
    result = transcriber(base, arabic, monkeypatch).transcribe(b"audio", None)
    assert base.calls == ["detect"] and arabic.calls == ["ar"]
    assert result.language == "ar" and not result.language_given


def test_without_the_arabic_model_arabic_uses_the_main_model(monkeypatch) -> None:
    base = FakeModel("base")
    result = transcriber(base, None, monkeypatch).transcribe(b"audio", "ar")
    assert base.calls == ["ar"] and result.model == "base"


def test_the_arabic_model_is_optional_and_reported(tmp_path) -> None:
    from pathlib import Path

    from app.core.config import REPO_ROOT, Settings

    base_dir = REPO_ROOT / Settings(_env_file=None).models_dir / "faster-whisper-base"
    if not (base_dir / "model.bin").is_file():
        pytest.skip("faster-whisper base not downloaded")
    t = WhisperTranscriber(base_dir, "base", "cpu", 1, 1, 30, arabic_dir=Path(tmp_path) / "none")
    assert t.arabic_model_name is None and "not found" in (t.arabic_error or "")


# ------------------------------------------------------------------ Lebanese style (0.13.2)


@pytest.mark.parametrize(
    "text",
    [
        "ما في خطر.",
        "مافي خطر، الطريق فاضي.",
        "ما في أي خطر هون.",
        "مافي شي يخوف.",
        "ما في شي بيخوّف.",
        "فيك تقطع هلق.",
        "فيكي تقطعي الطريق.",
        "بتقدر تمرق من هون.",
        "فيك تمشي عادي.",
        "الطريق سالك.",
        "ما تخاف، الباب قدامك.",
        "لا تخافي.",
    ],
)
def test_lebanese_safety_claims_are_removed(text: str) -> None:
    assert claims_safety(text), text
    result = filter_answer(text, "ar-lb")
    assert result.rewritten and result.text == FALLBACK["ar-lb"]


@pytest.mark.parametrize(
    "text",
    [
        "مش متأكد إذا في باب.",
        "الطريق مش آمن.",
        "في خطر: سيارة قدامك.",
        "في درج قدامك، انتبه.",
        "فيك تعيد السؤال؟",
        "ما في شي مكتوب على اللافتة.",
        "ما في حدا قدامك.",
        "باب قدامك.",
    ],
)
def test_lebanese_warnings_and_uncertainty_are_kept(text: str) -> None:
    assert not claims_safety(text), text
    assert filter_answer(text, "ar-lb").text == text


def test_every_lebanese_sentence_passes_the_filter() -> None:
    from app.assistant.prompts import variant

    assert variant("ar", "lebanese") == "ar-lb"
    assert variant("ar", "standard") == "ar" and variant("fr", "lebanese") == "fr"
    assert NOT_SURE["ar-lb"] == "مش متأكد" and not claims_safety(NOT_SURE["ar-lb"])
    assert not claims_safety(FALLBACK["ar-lb"])
    for key, sentences in FIXED.items():
        assert "ar-lb" in sentences, key
        text = fixed(key, "ar-lb", minutes=30)
        assert text != fixed(key, "ar", minutes=30)
        assert detect_language(text) == "ar" and not claims_safety(text), key


def test_the_lebanese_prompt_asks_for_dialect_in_arabic_script() -> None:
    instruction = system_instruction("ar-lb")
    assert "Lebanese Arabic" in instruction and "Arabic script" in instruction
    assert "مش متأكد" in instruction
    assert "1 or 2 short sentences" in instruction


@pytest.mark.parametrize(
    ("seconds", "said"),
    [(1, "من ثانية واحدة"), (5, "من 5 ثواني"), (120, "من شي دقيقتين"), (300, "من شي 5 دقايق")],
)
def test_lebanese_age(seconds: int, said: str) -> None:
    assert age_text(seconds, "ar-lb") == said


def test_lebanese_warning_phrases() -> None:
    from app.streaming.obstacles import _NAMES, phrases

    assert phrases("car", "close")["ar-lb"] == "سيارة قدامك."
    assert phrases("person", "approaching")["ar-lb"] == "في حدا عم يقرّب."
    for label in _NAMES:
        for reason in ("close", "approaching"):
            assert not claims_safety(phrases(label, reason)["ar-lb"])


def test_mock_answers_in_lebanese_when_asked() -> None:
    now = datetime.now(UTC)
    frame = Evidence(
        image=BlurredJpeg.from_live_blurred(b"x"),
        kind="stored",
        captured_at=now,
        age_s=120,
        texts=(TextLine("EXIT", 0.9),),
    )
    context = Context("past", True, {"arabic_style": "lebanese"})
    answer = asyncio.run(MockProvider().answer("شو مكتوب؟", "ar", [frame], context))
    assert answer.text.startswith("مش متأكد.") and "من شي دقيقتين" in answer.text


def test_the_service_reads_the_phone_style_for_arabic_only() -> None:
    from app.assistant.service import QuestionService

    service = QuestionService.__new__(QuestionService)
    service._arabic_style = lambda: "lebanese"
    assert service._style("ar") == "lebanese" and service._style("en") is None
    service._arabic_style = lambda: "something else"
    assert service._style("ar") == "standard"
    service._arabic_style = None
    assert service._style("ar") is None
