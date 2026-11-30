"""Route a question to "now" (the live picture), "past" (stored frames) or "repeat" (say the
last answer again). Keyword rules only: no model is called for routing. A question with no
"past" and no "repeat" keyword is a "now" question.

"past" keywords (CLAUDE.md, with their inflections): earlier, before, I passed, previous,
tout à l'heure, avant, précédent, que j'ai passé.

"repeat" keywords (0.8.1): the user did not hear the spoken answer — "repeat", "say it again",
"I didn't hear", "what did you say", "répète", "redis", "je n'ai pas entendu". The last answer
is said again word for word, without a model call. "past" is checked first, so "repeat what
was written earlier" is a question about the past, not a repeat.

Arabic (0.12.0), Modern Standard Arabic and common Lebanese forms, matched after
`normalise` (no short vowels, one alef form, ى → ي), with an optional و / ف in front:
- past: سابقا, في وقت سابق, من قبل, قبل قليل, منذ قليل, قبل شوي, من شوي, مررت, مرقت, السابق;
- repeat: أعد, كرر, عيدها, لم أسمع, ما سمعت, ماذا قلت, شو قلت, مرة أخرى.
"""

import re
from dataclasses import dataclass
from typing import Literal

from app.assistant.language import normalise

Intent = Literal["now", "past", "repeat", "none"]  # none: not understood, so not routed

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
# Arabic (0.12.0): written in the normalised form (see `normalise`).
PAST_KEYWORDS_AR: tuple[str, ...] = (
    "في وقت سابق",
    "قبل قليل",
    "منذ قليل",
    "قبل شوي",
    "من شوي",
    "من قبل",
    "اللي مرقت",
    "الذي مررت",
    "التي مررت",
    "مررت",
    "مرقت",
    "سابقا",
    "السابقه",
    "السابقة",
    "السابق",
    "قبل",
)
_AR_PREFIX = r"(?:و|ف)?"
_PAST = [
    (keyword, re.compile(r"(?<!\w)" + re.escape(keyword) + r"(?![\w'])"))
    for keyword in PAST_KEYWORDS
] + [
    (keyword, re.compile(r"(?<!\w)" + _AR_PREFIX + re.escape(keyword) + r"(?!\w)"))
    for keyword in PAST_KEYWORDS_AR
]


# Phrases about hearing the answer, not about the scene. Normalised text (lower case, straight
# apostrophes). "couldn't hear" / "could not hear" also cover "I couldn't hear the answer".
REPEAT_KEYWORDS: tuple[str, ...] = (
    "je n'ai pas entendu",
    "j'ai pas entendu",
    "pas bien entendu",
    "what did you say",
    "say that again",
    "say it again",
    "couldn't hear",
    "could not hear",
    "didn't hear",
    "did not hear",
    "can't hear",
    "pouvez-vous répéter",
    "peux-tu répéter",
    "tu peux répéter",
    "répétez",
    "répète",
    "répéter",
    "repeat",
    "redis",
    "redire",
    "again please",
    "one more time",
    "encore une fois",
)
REPEAT_KEYWORDS_AR: tuple[str, ...] = (
    "لم اسمع",
    "ما سمعت",
    "ما سمعتك",
    "ماذا قلت",
    "شو قلت",
    "مرة اخري",
    "مرة ثانية",
    "مره ثانيه",
    "اعد",
    "اعيد",
    "اعيدي",
    "كرر",
    "كرري",
    "عيدها",  # bare "عيد" / "عيدي" left out: in MSA they also mean "holiday" (signs)
)
_REPEAT = [
    (keyword, re.compile(r"(?<!\w)" + re.escape(keyword) + r"(?![\w'])"))
    for keyword in REPEAT_KEYWORDS
] + [
    (keyword, re.compile(r"(?<!\w)" + _AR_PREFIX + re.escape(keyword) + r"(?!\w)"))
    for keyword in REPEAT_KEYWORDS_AR
]


@dataclass(frozen=True, slots=True)
class Route:
    intent: Intent
    keyword: str | None  # the "past" or "repeat" keyword found, None for "now"


def route(question: str) -> Route:
    text = normalise(question)
    for keyword, pattern in _PAST:
        if pattern.search(text):
            return Route("past", keyword)
    for keyword, pattern in _REPEAT:
        if pattern.search(text):
            return Route("repeat", keyword)
    return Route("now", None)
