"""Question language: English, French or Arabic (0.12.0).

Arabic is told by its script: a question with more Arabic letters than Latin letters is
Arabic. Otherwise a small word list is enough for spoken questions: French accents and common
French words against common English words. A tie (or no known word) gives English. Voice
questions take Whisper's own language instead.
"""

import re
import unicodedata
from typing import Literal

Language = Literal["en", "fr", "ar"]
LANGUAGES: tuple[Language, ...] = ("en", "fr", "ar")

ARABIC_LETTER = re.compile(r"[\u0620-\u064A\u066E-\u06D3\u06FA-\u06FF]")
LATIN_LETTER = re.compile(r"[a-zA-Zàâæçéèêëîïôœùûüÿ]")
# Arabic short vowels and other marks (tashkeel), the tatweel, and the alef forms: removed or
# unified so keyword matching does not depend on how the question was written or transcribed.
_AR_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_AR_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي"})  # noqa: RUF001 (Arabic letters)

FRENCH_CHARS = re.compile(r"[àâæçéèêëîïôœùûüÿ]")
WORD = re.compile(r"[a-zàâæçéèêëîïôœùûüÿ]+")

FRENCH_WORDS = frozenset(
    [
        "qu",
        "quoi",
        "que",
        "qui",
        "où",
        "est",
        "il",
        "elle",
        "ils",
        "y",
        "a",
        "ai",
        "avez",
        "as",
        "le",
        "la",
        "les",
        "un",
        "une",
        "des",
        "du",
        "de",
        "au",
        "aux",
        "je",
        "j",
        "me",
        "moi",
        "devant",
        "derrière",
        "tout",
        "heure",
        "était",
        "étaient",
        "écrit",
        "écrite",
        "sur",
        "mur",
        "porte",
        "avant",
        "précédent",
        "précédente",
        "c",
        "ce",
        "cet",
        "cette",
        "ces",
        "quel",
        "quelle",
        "quels",
        "quelles",
        "combien",
        "pourquoi",
        "comment",
        "vu",
        "passé",
        "voit",
        "vois",
        "maintenant",
        "dit",
        "dis",
        "lire",
        "lis",
        "peux",
        "pouvez",
        "panneau",
        "rue",
        "table",
        "ici",
        "là",
        "y'a",
        "ya",
    ]
)
ENGLISH_WORDS = frozenset(
    [
        "what",
        "whats",
        "is",
        "in",
        "front",
        "of",
        "me",
        "the",
        "was",
        "were",
        "written",
        "on",
        "wall",
        "door",
        "earlier",
        "before",
        "i",
        "there",
        "an",
        "did",
        "where",
        "which",
        "who",
        "how",
        "many",
        "see",
        "seen",
        "saw",
        "now",
        "right",
        "say",
        "says",
        "said",
        "read",
        "can",
        "could",
        "sign",
        "street",
        "table",
        "here",
        "this",
        "that",
        "these",
        "those",
        "passed",
        "previous",
        "previously",
        "ago",
        "it",
        "are",
    ]
)


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower()
    text = text.replace("’", "'").replace("`", "'")  # noqa: RUF001 (curly apostrophe)
    return _AR_MARKS.sub("", text).translate(_AR_ALEF)


def is_arabic(text: str) -> bool:
    arabic = len(ARABIC_LETTER.findall(text))
    return arabic > 0 and arabic >= len(LATIN_LETTER.findall(text))


def detect_language(text: str) -> Language:
    if is_arabic(text):
        return "ar"
    text = normalise(text)
    words = WORD.findall(text.replace("'", " "))
    french = sum(word in FRENCH_WORDS for word in words) + 2 * len(FRENCH_CHARS.findall(text))
    english = sum(word in ENGLISH_WORDS for word in words)
    return "fr" if french > english else "en"
