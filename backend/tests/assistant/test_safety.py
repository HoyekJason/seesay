"""Rule 1: never claim that something is safe. Every answer passes `filter_answer`."""

import pytest

from app.assistant.prompts import FIXED
from app.assistant.safety import FALLBACK, SafetyResult, claims_safety, filter_answer

BLOCKED = [
    # English
    "The street looks safe.",
    "You can cross safely.",
    "For your safety, wait here.",
    "This is the safest route.",
    "The left side is safer.",
    "It's SAFE to go.",
    "A safe-looking crossing.",
    # French
    "Le passage est sûr.",
    "La rue est sûre.",
    "Vous pouvez traverser sans danger.",
    "Vous êtes en sécurité ici.",
    "Traversez en toute sécurité.",
    "C'est un endroit sécuritaire.",
    "Le passage est sans risque.",
    "C'est SÛR.",
    # Arabic
    "الطريق آمن.",
    "المكان آمنة.",
    "يمكنك العبور بأمان.",
    "هذا المكان الآمن.",
]

ALLOWED = [
    # warnings: the rule is only never to CLAIM safety
    "The road is unsafe.",
    "It is not safe to cross here.",
    "It isn't safe.",
    "That is never safe.",
    "You cannot safely cross here.",
    "It is not entirely safe.",
    "Ce n'est pas sûr de traverser.",
    "La rue n'est pas sans danger.",
    "Vous n'êtes pas en sécurité ici.",
    "الطريق غير آمن.",
    "الطريق ليس آمنًا.",
    # uncertainty
    "I'm not sure what the sign says.",
    "Je ne suis pas sûr.",
    "Je ne suis pas sûre de ce qui est écrit.",
    "Je ne suis pas très sûr.",
    # other words that only look alike
    "C'est sûrement une porte.",
    "Le livre est sur la table.",
    "Make sure to listen.",
]


@pytest.mark.parametrize("text", BLOCKED)
def test_claims_of_safety_are_found_in_english_french_and_arabic(text: str) -> None:
    assert claims_safety(text)
    assert filter_answer(text, "en").rewritten


@pytest.mark.parametrize("text", ALLOWED)
def test_warnings_uncertainty_and_look_alikes_are_left_alone(text: str) -> None:
    assert not claims_safety(text)
    assert filter_answer(text, "en") == SafetyResult(text, rewritten=False)


def test_unsafe_and_not_safe_are_not_rewritten() -> None:
    for text in ("The stairs are unsafe.", "It is not safe to cross."):
        result = filter_answer(text, "en")
        assert result.text == text and not result.rewritten


def test_surement_is_not_rewritten() -> None:
    result = filter_answer("C'est sûrement la sortie.", "fr")
    assert result.text == "C'est sûrement la sortie." and not result.rewritten


def test_only_the_sentence_with_the_claim_is_removed() -> None:
    result = filter_answer("I see a door. The hallway is safe. It says EXIT.", "en")
    assert result.text == "I see a door. It says EXIT."
    assert result.rewritten and result.removed == ("The hallway is safe.",)


def test_a_warning_does_not_hide_a_claim_in_the_same_sentence() -> None:
    assert claims_safety("It's safe, not unsafe.")
    assert filter_answer("It is not safe. But the door is safe.", "en").text == "It is not safe."


@pytest.mark.parametrize(("language", "text"), [("en", "It is safe."), ("fr", "C'est sûr.")])
def test_nothing_left_gives_the_fixed_sentence_in_the_answers_language(language, text) -> None:
    result = filter_answer(text, language)
    assert result.text == FALLBACK[language] and result.rewritten


def test_arabic_answer_is_rewritten_too() -> None:
    result = filter_answer("يمكنك العبور بأمان.", "en")
    assert result.rewritten and not claims_safety(result.text)


def test_every_fixed_sentence_and_fallback_is_clean() -> None:
    sentences = list(FALLBACK.values())
    sentences += [text for messages in FIXED.values() for text in messages.values()]
    for sentence in sentences:
        assert not claims_safety(sentence.format(minutes=30)), sentence
