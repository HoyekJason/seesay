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
