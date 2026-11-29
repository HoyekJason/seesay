import pytest

from app.assistant.language import detect_language
from app.assistant.router import route


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("What is in front of me?", "en"),
        ("What was written on the wall earlier?", "en"),
        ("Qu'est-ce qu'il y a devant moi ?", "fr"),
        ("Qu'est-ce qui était écrit sur le mur tout à l'heure ?", "fr"),
        ("Qu’est-ce qui est écrit ?", "fr"),  # noqa: RUF001 (curly apostrophe)
        ("exit", "en"),  # nothing known: English
    ],
)
def test_language(text: str, language: str) -> None:
    assert detect_language(text) == language


@pytest.mark.parametrize(
    ("text", "intent", "keyword"),
    [
        ("What is in front of me?", "now", None),
        ("Qu'est-ce qu'il y a devant moi ?", "now", None),  # "devant" contains "avant"
        ("What was written on the wall earlier?", "past", "earlier"),
        ("What did the sign say before?", "past", "before"),
        ("What was on the door I passed?", "past", "i passed"),
        ("Read the previous sign", "past", "previous"),
        ("Qu'est-ce qui était écrit sur le mur tout à l'heure ?", "past", "tout à l'heure"),
        ("Le panneau que j'ai passé disait quoi ?", "past", "que j'ai passé"),
        ("Qu'y avait-il avant ?", "past", "avant"),
        ("La porte précédente", "past", "précédente"),
        ("What does it say?", "now", None),  # no keyword: now
        ("Is there a door?", "now", None),
    ],
)
def test_route_by_keywords_only_and_no_keyword_is_now(text, intent, keyword) -> None:
    decided = route(text)
    assert decided.intent == intent and decided.keyword == keyword


@pytest.mark.parametrize(
    ("text", "keyword"),
    [
        ("I couldn't hear the answer, can you repeat it?", "couldn't hear"),
        ("Repeat please", "repeat"),
        ("Can you say that again?", "say that again"),
        ("What did you say?", "what did you say"),
        ("Sorry, I didn't hear", "didn't hear"),
        ("Tu peux répéter ?", "tu peux répéter"),
        ("Répète s'il te plaît", "répète"),
        ("Je n'ai pas entendu la réponse", "je n'ai pas entendu"),
        ("Je n’ai pas entendu", "je n'ai pas entendu"),  # noqa: RUF001 (curly apostrophe)
        ("Redis-moi ça", "redis"),
    ],
)
def test_repeat_is_recognised_by_keywords(text: str, keyword: str) -> None:
    assert route(text).intent == "repeat"
    assert route(text).keyword == keyword


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("Repeat what was written earlier", "past"),  # about the past: search, not a repeat
        ("Which button do I press?", "now"),
        ("Can I pass or is the door closed?", "now"),
        ("Is this a repeated pattern?", "now"),  # "repeated" is not "repeat"
    ],
)
def test_repeat_does_not_catch_other_questions(text: str, intent: str) -> None:
    assert route(text).intent == intent
