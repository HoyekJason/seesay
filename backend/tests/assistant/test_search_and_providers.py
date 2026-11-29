"""Search scoring (no database), prompts, and the privacy guard of the providers."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.assistant.llm import UnavailableProvider, build_provider
from app.assistant.llm.base import BlurredJpeg, Context, Evidence, TextLine
from app.assistant.llm.mock import MockProvider
from app.assistant.prompts import age_text, describe_frames
from app.core.config import Settings
from app.retrieval.search import ScoreParts, SearchHit, Weights, combine, rank, rescale_cosine

WEIGHTS = Weights(
    text=0.4, vector=0.4, recency=0.2, vector_floor=0.15, vector_ceiling=0.35, half_life_s=300
)
NOW = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)


def hit(total: float, age_s: float) -> SearchHit:
    return SearchHit(
        frame_id=uuid.uuid4(),
        captured_at=NOW - timedelta(seconds=age_s),
        age_s=age_s,
        score=ScoreParts(0, 0, 0, total, None),
        matched_text=None,
    )


def test_score_parts_and_total() -> None:
    parts = combine(text_sim=1.0, cosine=0.25, age_s=300, weights=WEIGHTS)
    assert (parts.text, parts.vector, parts.recency) == (1.0, 0.5, 0.5)
    assert parts.total == pytest.approx(0.4 + 0.2 + 0.1)
    assert parts.cosine == 0.25


def test_a_frame_without_text_or_embedding_still_ranks_by_time() -> None:
    parts = combine(text_sim=None, cosine=None, age_s=0, weights=WEIGHTS)
    assert (parts.text, parts.vector, parts.recency, parts.total) == (0.0, 0.0, 1.0, 0.2)


@pytest.mark.parametrize(("cosine", "scaled"), [(0.1, 0.0), (0.15, 0.0), (0.25, 0.5), (0.5, 1.0)])
def test_cosine_is_rescaled_between_floor_and_ceiling(cosine, scaled) -> None:
    assert rescale_cosine(cosine, 0.15, 0.35) == pytest.approx(scaled)


def test_top_k_by_total_and_the_newer_frame_wins_a_tie() -> None:
    old, new, best, low = hit(0.5, 600), hit(0.5, 30), hit(0.9, 900), hit(0.1, 1)
    assert rank([old, low, new, best], 3) == [best, new, old]


def test_age_is_said_in_the_questions_language() -> None:
    assert age_text(42, "en") == "42 seconds ago"
    assert age_text(185, "en") == "about 3 minutes ago"
    assert age_text(42, "fr") == "il y a 42 secondes"
    assert age_text(60, "fr") == "il y a environ 1 minute"


def evidence(image: bytes, **kw) -> Evidence:
    return Evidence(image=image, kind="stored", captured_at=NOW, age_s=120, **kw)  # type: ignore[arg-type]


def test_frames_without_ocr_ask_the_model_to_read_the_picture_itself() -> None:
    text = describe_frames([evidence(BlurredJpeg.from_stored(b"x"))], "en")
    assert "none read" in text and "read it yourself" in text
    text = describe_frames(
        [
            evidence(
                BlurredJpeg.from_stored(b"x"), texts=(TextLine("EXIT", 0.91),), labels=("door",)
            )
        ],
        "en",
    )
    assert '"EXIT" (OCR confidence 0.91)' in text and "door" in text and "2 minutes ago" in text


@pytest.mark.parametrize(
    "provider",
    [MockProvider(), UnavailableProvider("gemini", "not_configured")],
)
def test_providers_refuse_an_image_that_is_not_known_to_be_blurred(provider) -> None:
    context = Context("past", weak_evidence=False)
    with pytest.raises(TypeError, match="BlurredJpeg"):
        asyncio.run(provider.answer("q", "en", [evidence(b"\xff\xd8 raw jpeg")], context))


def test_gemini_refuses_an_unblurred_image_before_sending_anything() -> None:
    from app.assistant.llm.gemini import GeminiProvider

    provider = GeminiProvider("test-key-not-real", "test-model", timeout_s=1)
    with pytest.raises(TypeError, match="BlurredJpeg"):
        asyncio.run(provider.answer("q", "en", [evidence(b"\xff\xd8 raw")], Context("now", False)))


def test_gemini_is_configured_for_one_request_and_no_retries() -> None:
    from app.assistant.llm.gemini import GeminiProvider

    provider = GeminiProvider("test-key-not-real", "test-model", timeout_s=10)
    options = provider._client._api_client._http_options
    assert options.retry_options.attempts == 1 and options.timeout == 10_000


def test_gemini_thinks_as_little_as_configured() -> None:
    from app.assistant.llm.gemini import GeminiProvider

    sent: dict = {}

    async def capture(**kwargs):  # no network: records the request
        sent.update(kwargs)
        raise RuntimeError("not sent")

    provider = GeminiProvider(
        "test-key-not-real", "test-model", timeout_s=5, thinking_level="minimal"
    )
    provider._client.aio.models.generate_content = capture
    asyncio.run(
        provider.answer("q", "en", [evidence(BlurredJpeg.from_stored(b"x"))], Context("now", False))
    )
    assert str(sent["config"].thinking_config.thinking_level.value) == "MINIMAL"

    default = GeminiProvider("test-key-not-real", "test-model", timeout_s=5)
    default._client.aio.models.generate_content = capture
    asyncio.run(
        default.answer("q", "en", [evidence(BlurredJpeg.from_stored(b"x"))], Context("now", False))
    )
    assert sent["config"].thinking_config is None  # the model's own default


def test_thinking_level_defaults_to_minimal_and_reaches_the_provider() -> None:
    assert Settings(_env_file=None).gemini_thinking_level == "minimal"
    settings = Settings(
        _env_file=None, vision_provider="gemini", gemini_api_key="test-key-not-real",
        gemini_model="test-model", gemini_thinking_level="low",
    )  # fmt: skip
    provider = build_provider(settings)
    assert provider._thinking.thinking_level.value == "LOW"


def test_gemini_without_key_answers_honestly_instead_of_failing_to_start() -> None:
    provider = build_provider(Settings(_env_file=None, vision_provider="gemini"))
    assert isinstance(provider, UnavailableProvider) and provider.reason == "not_configured"


def test_mock_answers_in_french_with_the_age_and_says_not_sure_when_weak() -> None:
    frame = evidence(BlurredJpeg.from_stored(b"x"), texts=(TextLine("SORTIE", 0.9),))
    answer = asyncio.run(MockProvider().answer("q", "fr", [frame], Context("past", True)))
    assert answer.text == 'Je ne suis pas sûr. Le texte lu est "SORTIE" (il y a environ 2 minutes).'
    assert answer.uncertain


def test_gemini_honours_a_shorter_timeout_for_the_retry() -> None:
    import time

    from app.assistant.llm.gemini import GeminiProvider

    provider = GeminiProvider("test-key-not-real", "test-model", timeout_s=12)

    async def never_answers(**kwargs):  # no network: stands in for a slow Gemini
        await asyncio.sleep(30)

    provider._client.aio.models.generate_content = never_answers
    frame = evidence(BlurredJpeg.from_stored(b"x"))
    start = time.perf_counter()
    answer = asyncio.run(
        provider.answer("q", "en", [frame], Context("past", False), timeout_s=0.05)
    )
    assert answer.error == "timeout" and not answer.ok and answer.requested
    assert time.perf_counter() - start < 2


def test_the_model_is_told_that_ocr_may_be_wrong_and_to_read_the_picture() -> None:
    from app.assistant.prompts import system_instruction

    for language in ("en", "fr"):
        rules = system_instruction(language)
        assert "can be misspelled" in rules and "Read the text in the picture yourself" in rules
        assert "Never add text that you cannot see" in rules
    frame = evidence(BlurredJpeg.from_stored(b"x"), texts=(TextLine("DEVGPS", 0.93),))
    assert "may be wrong or incomplete" in describe_frames([frame], "en")
