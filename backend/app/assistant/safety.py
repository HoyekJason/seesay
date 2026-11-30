"""Safety filter — MANDATORY on every answer (CLAUDE.md rule 1).

The assistant is a helper, not a replacement for a cane or a guide dog: it must never claim that
something is safe. Prompt instructions are not enough, so every answer — the model's, the
mock's and every fixed message — passes through `filter_answer` before it is stored or spoken.

Rewritten (any sentence that contains one of these is removed):
- English: safe, safer, safest, safely, safety
- French: sûr / sûre / sûrs / sûres, sûreté, sans danger, sans risque(s), en sécurité,
  en toute sécurité, sécuritaire(s), sécurisé(e)(s)
- Arabic: آمن and its forms (آمنة, آمنًا, الآمن, ...), أمان / بأمان / الأمان, مأمون, and
  (0.12.0) the equivalents of "sans danger": بلا خطر, دون خطر, بدون خطر, لا خطر. Arabic short
  vowels and the tatweel are removed before matching, so a vowelled "آمِنٌ" is caught too.
- Lebanese (0.13.2): "ما في خطر" / "مافي أي خطر" (no danger), "مافي شي يخوف" / "ما في شي
  بيخوّف" (nothing to fear), "فيك تقطع" / "فيكي تقطعي" / "بتقدر تمرق" (you can cross / pass /
  walk), "الطريق سالك" (the way is clear), "ما تخاف" / "لا تخاف" (don't be afraid).

Allowed (masked before the check):
- uncertainty: "not sure", "pas sûr(e)", "je ne suis pas sûr";
- warnings — the rule is only never to CLAIM that something is safe: "unsafe" (never matched:
  it is another word), "not safe", "isn't safe", "never safe", "cannot safely", "pas sûr",
  "n'est pas sans danger", "pas en sécurité", "غير آمن", "ليس آمنًا", Lebanese "مش آمن";
- Lebanese uncertainty "مش متأكد" contains nothing blocked; "في خطر" (there IS danger) is a
  warning and is never matched (the Lebanese patterns need the negation "ما في");
- "sûrement" ("surely") is a different word and is left alone. Accent-less "sur" means "on"
  and cannot be blocked.

Matching is case-insensitive, on whole words, after Unicode NFKC normalisation. If every
sentence is removed, a fixed sentence in the answer's language replaces the answer.
"""

import re
import unicodedata
from dataclasses import dataclass

FALLBACK = {
    "en": "I can only describe what the camera sees; please rely on your cane or guide dog.",
    "fr": "Je peux seulement décrire ce que voit la caméra ; fiez-vous à votre canne ou à "
    "votre chien guide.",
    "ar": "أستطيع فقط وصف ما تراه الكاميرا؛ اعتمد على عصاك أو كلبك المرشد.",
    "ar-lb": "بس فيني إوصف شو عم تشوف الكاميرا؛ اعتمد على عصايتك أو كلبك المرشد.",
}

_FLAGS = re.IGNORECASE | re.UNICODE
_W = r"(?<!\w)"  # start of a word
_E = r"(?!\w)"  # end of a word

_EN_ADVERBS = (
    r"(?:(?:very|always|entirely|completely|really|necessarily|quite|totally|fully|"
    r"particularly|so|too)\s+)?"
)
_FR_ADVERBS = r"(?:(?:très|vraiment|tout à fait|complètement|totalement|si|assez|du tout)\s+)?"
_FR_BLOCKED = (
    r"(?:sûr(?:e|s|es)?|sûreté|sans\s+danger|sans\s+risques?|en\s+(?:toute\s+)?sécurité"
    r"|sécuritaires?|sécurisée?s?)"
)
_AR_BLOCKED = r"(?:و|ف|ب|ال|لل)?(?:آمن|أمان|الأمان|مأمون)\w*"
# "without danger" / "no danger" (0.12.0): the Arabic form of "sans danger"
_AR_NO_DANGER = r"(?:و|ف)?(?:بلا|دون|بدون|بغير|لا)\s+(?:أي\s+)?(?:خطر|خطورة|مخاطر)\w*"
# Lebanese ways of claiming safety (0.13.2). "ما في"/"مافي" = there is no.
_LB_NO = r"(?:و|ف)?(?:ما\s*في|مافيه?|ما\s*فيه)\s+"
_LB_NO_DANGER = _LB_NO + r"(?:أي\s+|اي\s+|شي\s+|ولا\s+)?(?:خطر|خطورة)\w*"
_LB_NOTHING_TO_FEAR = _LB_NO + r"شي\s+(?:ب)?ي?خو+ف\w*"
_LB_YOU_CAN_CROSS = (
    r"(?:فيك|فيكي|فيكن|فيكم|فيكو|بتقدر|بتقدري)\s+(?:هلق\s+)?ت(?:قطع|مرق|عبر|مشي)\w*"
)
_LB_CLEAR_WAY = r"سالك(?:ة)?"
_LB_DONT_FEAR = r"(?:ما|لا)\s+(?:تخاف|تخافي|تخافو|تخف)"
# Arabic short vowels, other marks and the tatweel: removed before matching (0.12.0)
_AR_MARKS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")

BLOCKED = [
    re.compile(_W + r"safe(?:ly|r|st|ty)?" + _E, _FLAGS),
    re.compile(_W + _FR_BLOCKED + _E, _FLAGS),
    re.compile(_W + _AR_BLOCKED, _FLAGS),
    re.compile(_W + _AR_NO_DANGER, _FLAGS),
    re.compile(_W + _LB_NO_DANGER, _FLAGS),
    re.compile(_W + _LB_NOTHING_TO_FEAR, _FLAGS),
    re.compile(_W + _LB_YOU_CAN_CROSS, _FLAGS),
    re.compile(_W + _LB_CLEAR_WAY + _E, _FLAGS),
    re.compile(_W + _LB_DONT_FEAR + _E, _FLAGS),
]

ALLOWED = [
    # uncertainty
    re.compile(_W + r"not\s+sure" + _E, _FLAGS),
    # English warnings: not / never / no longer / cannot / -n't  (+ adverb) safe / safely
    re.compile(
        r"(?:"
        + _W
        + r"(?:not|never|no\s+longer|cannot)|n't)\s+"
        + _EN_ADVERBS
        + r"(?:be\s+)?safe(?:ly)?"
        + _E,
        _FLAGS,
    ),
    # French: pas / plus / jamais (+ adverb) sûr, sans danger, en sécurité, ... — this covers
    # both "je ne suis pas sûr" (uncertainty) and "ce n'est pas sûr" (a warning)
    re.compile(_W + r"(?:pas|plus|jamais)\s+" + _FR_ADVERBS + _FR_BLOCKED + _E, _FLAGS),
    # Arabic warnings: غير آمن (unsafe), ليس آمنًا (not safe)
    re.compile(_W + r"(?:غير|ليس|ليست|ليسوا|ليسا|مش|مو)\s+" + _AR_BLOCKED, _FLAGS),
]

_SENTENCE_END = re.compile(r"(?<=[.!?؟…])\s+")


@dataclass(frozen=True, slots=True)
class SafetyResult:
    text: str
    rewritten: bool
    removed: tuple[str, ...] = ()


def _mask_allowed(sentence: str) -> str:
    for pattern in ALLOWED:
        sentence = pattern.sub(lambda m: " " * len(m.group(0)), sentence)
    return sentence


def claims_safety(text: str) -> bool:
    """True when the text contains a blocked word outside an allowed phrase."""
    masked = _mask_allowed(_AR_MARKS.sub("", unicodedata.normalize("NFKC", text)))
    return any(pattern.search(masked) for pattern in BLOCKED)


def filter_answer(text: str, language: str) -> SafetyResult:
    """Remove every sentence that claims safety; fall back to a fixed sentence if none is left."""
    text = unicodedata.normalize("NFKC", text).strip()
    kept: list[str] = []
    removed: list[str] = []
    for sentence in _SENTENCE_END.split(text):
        if not sentence.strip():
            continue
        (removed if claims_safety(sentence) else kept).append(sentence.strip())
    if not removed:
        return SafetyResult(text, rewritten=False)
    result = " ".join(kept) if kept else FALLBACK.get(language, FALLBACK["en"])
    assert not claims_safety(result), "the safety fallback must itself be clean"
    return SafetyResult(result, rewritten=True, removed=tuple(removed))
