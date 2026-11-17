"""Route a question to "now" (the live picture) or "past" (stored frames). Keyword rules only:
no model is called for routing. A question with no "past" keyword is a "now" question.

"past" keywords (CLAUDE.md, with their inflections): earlier, before, I passed, previous,
tout à l'heure, avant, précédent, que j'ai passé.
"""

import re
from dataclasses import dataclass
from typing import Literal

from app.assistant.language import normalise

Intent = Literal["now", "past", "none"]  # none: not understood, so not routed

# Longest phrases first, so the reported keyword is the most specific one.
PAST_KEYWORDS: tuple[str, ...] = (
    "que j'ai passé",
    "que j'ai passée",
    "tout à l'heure",
    "précédemment",
    "précédente",
    "précédent",
    "previously",
    "i passed",
    "previous",
    "earlier",
    "before",
    "avant",
)
_PAST = [
    (keyword, re.compile(r"(?<!\w)" + re.escape(keyword) + r"(?![\w'])"))
    for keyword in PAST_KEYWORDS
]


@dataclass(frozen=True, slots=True)
class Route:
    intent: Intent
    keyword: str | None  # the "past" keyword found, None for "now"


def route(question: str) -> Route:
    text = normalise(question)
    for keyword, pattern in _PAST:
        if pattern.search(text):
            return Route("past", keyword)
    return Route("now", None)
