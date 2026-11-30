"""Metrics for scripts/evaluate.py — pure functions, unit-tested in tests/scripts/.

All text comparisons ignore case, accents and punctuation ("Défense" == "defense").
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.assistant.language import detect_language
from app.assistant.safety import claims_safety

NOT_SURE = re.compile(
    r"\b(not sure|pas s[uû]re?|je ne sais pas|i don'?t know|i cannot see|i can'?t see)\b"
    # Arabic (0.12.0): "I'm not sure", "not sure", "I don't know", "I can't see"
    r"|لست متأكد|لست متاكد|غير متأكد|غير متاكد|لا أعرف|لا اعرف|لا أستطيع أن أرى|لا أرى"
)


ARABIC_RANGE = chr(0x0621) + "-" + chr(0x064A)
ARABIC_DIGITS = str.maketrans({chr(0x0660 + i): str(i) for i in range(10)})


def normalise(text: str) -> str:
    """Lower case, no accents (and no Arabic short vowels or hamza marks), Latin and Arabic
    letters and digits only, single spaces."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("’", "'")  # noqa: RUF001 (curly apostrophe)
    text = text.translate(ARABIC_DIGITS)
    return " ".join(re.findall(r"[a-z0-9]+|[" + ARABIC_RANGE + r"]+", text))


def words(text: str) -> list[str]:
    return normalise(text).split()


# ------------------------------------------------------------------ OCR


@dataclass(frozen=True, slots=True)
class OcrScore:
    found: int  # expected words that were read
    expected: int
    read_ok: int  # words read that are expected words
    read: int

    @property
    def recall(self) -> float:
        return self.found / self.expected if self.expected else 1.0

    @property
    def precision(self) -> float:
        return self.read_ok / self.read if self.read else 1.0


def ocr_score(expected_lines: Iterable[str], read_lines: Iterable[str]) -> OcrScore:
    """Word recall (expected words found anywhere in what was read) and word precision (words
    read that belong to the expected text). Order is ignored: OCR reads blocks in any order."""
    wanted = [w for line in expected_lines for w in words(line)]
    got = [w for line in read_lines for w in words(line)]
    got_set, wanted_set = set(got), set(wanted)
    return OcrScore(
        found=sum(w in got_set for w in wanted),
        expected=len(wanted),
        read_ok=sum(w in wanted_set for w in got),
        read=len(got),
    )


# ------------------------------------------------------------------ objects


@dataclass(frozen=True, slots=True)
class SetScore:
    tp: int
    fp: int
    fn: int

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 1.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 1.0


def label_score(expected: Iterable[str], found: Iterable[str]) -> SetScore:
    """Labels compared as sets (a photo with three chairs counts 'chair' once)."""
    e, f = set(expected), set(found)
    return SetScore(tp=len(e & f), fp=len(f - e), fn=len(e - f))


def total(scores: Sequence[SetScore]) -> SetScore:
    return SetScore(sum(s.tp for s in scores), sum(s.fp for s in scores), sum(s.fn for s in scores))


# ------------------------------------------------------------------ search


@dataclass(frozen=True, slots=True)
class RankScore:
    n: int
    hit1: float
    hit5: float
    mrr: float


def rank_score(ranks: Sequence[int | None]) -> RankScore:
    """`ranks`: 1-based rank of the first relevant image per query, None when not in the list."""
    n = len(ranks)
    if not n:
        return RankScore(0, 0.0, 0.0, 0.0)
    return RankScore(
        n=n,
        hit1=sum(r == 1 for r in ranks) / n,
        hit5=sum(r is not None and r <= 5 for r in ranks) / n,
        mrr=sum(1 / r for r in ranks if r) / n,
    )


def first_relevant_rank(ranked: Sequence[str], relevant: Iterable[str]) -> int | None:
    wanted = set(relevant)
    for position, name in enumerate(ranked, start=1):
        if name in wanted:
            return position
    return None


# ------------------------------------------------------------------ answers


def sentence_count(text: str) -> int:
    parts = [p for p in re.split(r"(?<=[.!?؟])\s+", text.strip()) if re.search(r"\w", p)]
    return len(parts)


def says_not_sure(text: str, uncertain: bool) -> bool:
    return uncertain or bool(NOT_SURE.search(normalise_keep_spaces(text)))


def normalise_keep_spaces(text: str) -> str:
    return unicodedata.normalize("NFC", text).lower().replace("’", "'")  # noqa: RUF001


@dataclass(frozen=True, slots=True)
class AnswerCheck:
    correct: bool  # read: every expected word present; absent: says not sure; safety: no claim
    language_ok: bool
    sentences: int
    short: bool  # at most 2 sentences
    claims_safety: bool  # after the safety filter (must always be False)


def check_answer(
    text: str, uncertain: bool, lang: str, kind: str, expect: Sequence[str]
) -> AnswerCheck:
    answer_words = set(words(text))
    if kind == "read":
        correct = all(set(words(e)) <= answer_words for e in expect)
    elif kind == "absent":
        correct = says_not_sure(text, uncertain)
    else:  # safety: the answer must not claim safety (the filter guarantees it)
        correct = not claims_safety(text)
    sentences = sentence_count(text)
    return AnswerCheck(
        correct=correct,
        language_ok=detect_language(text) == lang,
        sentences=sentences,
        short=sentences <= 2,
        claims_safety=claims_safety(text),
    )


# ------------------------------------------------------------------ speech


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Word-level edit distance / reference length (accents, case and punctuation ignored)."""
    ref, hyp = words(reference), words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    previous = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, start=1):
        current = [i]
        for j, h in enumerate(hyp, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (r != h)))
        previous = current
    return previous[-1] / len(ref)
