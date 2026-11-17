"""Question language: English or French (Arabic is out of scope for now).

A small word list is enough for spoken questions: French accents and common French words
against common English words. A tie (or no known word) gives English. Voice questions later
take Whisper's own language instead.
"""

import re
import unicodedata
from typing import Literal

Language = Literal["en", "fr"]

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
    return text.replace("’", "'").replace("`", "'")  # noqa: RUF001 (curly apostrophe)


def detect_language(text: str) -> Language:
    text = normalise(text)
    words = WORD.findall(text.replace("'", " "))
    french = sum(word in FRENCH_WORDS for word in words) + 2 * len(FRENCH_CHARS.findall(text))
    english = sum(word in ENGLISH_WORDS for word in words)
    return "fr" if french > english else "en"
