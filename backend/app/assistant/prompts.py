"""Prompt for the vision model, and the fixed sentences the assistant says without a model.

Rules given to the model (and enforced afterwards where possible):
- answer only from the frames, their OCR text and their object labels; never invent;
- the OCR text is a hint that may be wrong: read the picture itself and trust it (0.7.1 —
  the evaluation showed the model repeating OCR errors such as "DEVGPS");
- 1 to 2 short sentences, in the question's language (Arabic: Modern Standard Arabic, even
  for a question asked in a dialect, 0.12.0);
- "I'm not sure" / "Je ne suis pas sûr" when the evidence is weak, plus what IS known;
- for past frames, say how long ago they were seen;
- never say that something is safe (the safety filter enforces it anyway).
"""

import json

from app.assistant.llm.base import Context, Evidence

LANGUAGE_NAME = {
    "en": "English",
    "fr": "French",
    "ar": "Modern Standard Arabic (fusha), even if the question is in a dialect",
    # Arabic style "Lebanese" (0.13.2): the phone's setting
    "ar-lb": "Lebanese Arabic (the spoken Lebanese dialect, as people talk in Beirut), "
    "written in Arabic script, not Modern Standard Arabic and not in Latin letters",
}

ARABIC_STYLES = ("standard", "lebanese")


def variant(language: str, arabic_style: str | None) -> str:
    """The wording to use: "ar-lb" for Arabic with the Lebanese style (0.13.2), else the
    question's language. Stored questions keep "ar"; only the words change."""
    return "ar-lb" if language == "ar" and arabic_style == "lebanese" else language


SYSTEM = """You describe camera pictures for a blind or visually impaired person.
Rules:
1. Answer ONLY from the pictures given and the text and object labels listed for them. Never
   invent text, objects or layout. Faces in the pictures are blurred on purpose: never try to
   say who someone is. Only when a picture's notes say "Known person: <name>", you may say
   that this person (by that name) is in the picture; call anyone else "a person".
2. The text listed under "Text read by OCR" is an automatic reading: it can be misspelled,
   cut off or incomplete. Read the text in the picture yourself. When the picture shows it
   clearly, say what the picture shows, not the OCR reading; use the OCR text only as a hint.
   Never add text that you cannot see in the picture.
3. Answer in {language}, in 1 or 2 short sentences meant to be spoken aloud.
4. If the evidence is weak (nothing relevant, unreadable or low-confidence text, a blurry
   picture, or you are unsure), start with "{not_sure}" and then say what IS visible.
5. For pictures seen earlier, say how long ago they were seen, using the age given.
6. Never say that something or somewhere is safe, or that it is safe to do something.
   You are a helper, not a replacement for a cane or a guide dog.
Reply with JSON only: {{"answer": "<what to say>", "uncertain": <true|false>}}"""

NOT_SURE = {
    "en": "I'm not sure",
    "fr": "Je ne suis pas sûr",
    "ar": "لست متأكدًا",
    "ar-lb": "مش متأكد",
}

FIXED = {
    "no_live_frame": {
        "en": "I don't have a current view from the camera right now.",
        "fr": "Je n'ai pas d'image actuelle de la caméra pour le moment.",
        "ar": "ليست لديّ صورة حالية من الكاميرا الآن.",
        "ar-lb": "ما عندي صورة هلق من الكاميرا.",
    },
    "no_evidence": {
        "en": "I'm not sure: I haven't seen anything matching that in the last {minutes} minutes.",
        "fr": "Je ne suis pas sûr : je n'ai rien vu de tel dans les {minutes} dernières minutes.",
        "ar": "لست متأكدًا: لم أرَ شيئًا كهذا خلال آخر {minutes} دقيقة.",
        "ar-lb": "مش متأكد: ما شفت شي متل هيك بآخر {minutes} دقيقة.",
    },
    "not_understood": {
        "en": "I didn't catch that. Please ask again.",
        "fr": "Je n'ai pas compris. Pouvez-vous répéter ?",
        "ar": "لم أفهم. من فضلك اسأل مرة أخرى.",
        "ar-lb": "ما فهمت عليك. فيك تعيد السؤال؟",
    },
    "nothing_to_repeat": {
        "en": "I haven't answered anything yet. Please ask your question.",
        "fr": "Je n'ai encore rien répondu. Posez votre question.",
        "ar": "لم أُجب عن أي شيء بعد. من فضلك اطرح سؤالك.",
        "ar-lb": "بعد ما جاوبت على شي. اسأل سؤالك.",
    },
    "provider_error": {
        "en": "I can't answer right now.",
        "fr": "Je ne peux pas répondre pour le moment.",
        "ar": "لا أستطيع الإجابة الآن.",
        "ar-lb": "ما فيني جاوب هلق.",
    },
    "rate_limited": {
        "en": "I can't answer right now: too many questions in the last minute. "
        "Please ask again in a moment.",
        "fr": "Je ne peux pas répondre pour le moment : trop de questions dans la dernière "
        "minute. Redemandez dans un instant.",
        "ar": "لا أستطيع الإجابة الآن: أسئلة كثيرة في الدقيقة الأخيرة. اسأل مرة أخرى بعد لحظة.",
        "ar-lb": "ما فيني جاوب هلق: في أسئلة كتير بآخر دقيقة. رجاع اسأل بعد شوي.",
    },
    "daily_limit": {
        "en": "I can't answer any more questions today: the daily limit has been reached.",
        "fr": "Je ne peux plus répondre aujourd'hui : la limite quotidienne est atteinte.",
        "ar": "لا أستطيع الإجابة عن مزيد من الأسئلة اليوم: بلغتُ الحد اليومي.",
        "ar-lb": "ما فيني جاوب على أسئلة تانية اليوم: وصلنا للحد اليومي.",
    },
}


def fixed(key: str, language: str, **values: object) -> str:
    """`language` may be a variant ("ar-lb"); a missing variant falls back to its language."""
    sentences = FIXED[key]
    text = sentences.get(language) or sentences.get(language.split("-")[0]) or sentences["en"]
    return text.format(**values)


def system_instruction(language: str) -> str:
    return SYSTEM.format(
        language=LANGUAGE_NAME.get(language, "English"),
        not_sure=NOT_SURE.get(language, NOT_SURE["en"]),
    )


def age_text(age_s: float, language: str) -> str:
    """Human age for the model to repeat ("about 3 minutes ago")."""
    seconds = max(0, round(age_s))
    if language == "ar-lb":  # Lebanese (0.13.2): "من شي 5 دقايق" = about 5 minutes ago
        if seconds < 60:
            return f"من {_arabic_count(seconds, 'ثانية', 'ثانيتين', 'ثواني')}"
        minutes = round(seconds / 60)
        return f"من شي {_arabic_count(minutes, 'دقيقة', 'دقيقتين', 'دقايق')}"
    if language == "ar":
        if seconds < 60:
            return f"منذ {_arabic_count(seconds, 'ثانية', 'ثانيتين', 'ثوانٍ')}"
        minutes = round(seconds / 60)
        return f"منذ حوالي {_arabic_count(minutes, 'دقيقة', 'دقيقتين', 'دقائق')}"
    if language == "fr":
        if seconds < 60:
            return f"il y a {seconds} secondes"
        minutes = round(seconds / 60)
        return f"il y a environ {minutes} minute{'s' if minutes > 1 else ''}"
    if seconds < 60:
        return f"{seconds} seconds ago"
    minutes = round(seconds / 60)
    return f"about {minutes} minute{'s' if minutes > 1 else ''} ago"


def _arabic_count(n: int, one: str, two: str, few: str) -> str:
    """Arabic counted noun: 1 and 2 have their own forms, 3-10 take the plural, 11 and up
    the singular."""
    if n == 1:
        return f"{one} واحدة"
    if n == 2:
        return two
    return f"{n} {few if 3 <= n <= 10 else one}"


def describe_frames(frames: list[Evidence], language: str) -> str:
    """The text part of the prompt: one block per picture, in the order the images are sent."""
    blocks = []
    for index, frame in enumerate(frames, start=1):
        if frame.kind == "live":
            header = f"Picture {index}: the live camera view, {age_text(frame.age_s, language)}."
        else:
            header = f"Picture {index}: seen {age_text(frame.age_s, language)}."
        texts = (
            "; ".join(f'"{t.text}" (OCR confidence {t.confidence:.2f})' for t in frame.texts)
            or "none read (the picture may still show text: read it yourself if you can)"
        )
        labels = ", ".join(frame.labels) or "none detected"
        known = (
            f"\n  Known person: {json.dumps(frame.keeper, ensure_ascii=False)} (the user's "
            "keeper, recognised on the server; their face is blurred in the picture)"
            if frame.keeper
            else ""
        )
        blocks.append(
            f"{header}\n  Text read by OCR (automatic, may be wrong or incomplete): {texts}\n"
            f"  Objects detected: {labels}{known}"
        )
    return "\n".join(blocks)


def user_prompt(question: str, language: str, frames: list[Evidence], context: Context) -> str:
    strength = "WEAK: start with the not-sure phrase" if context.weak_evidence else "normal"
    kind = (
        "about what is in front of the person now"
        if context.intent == "now"
        else "about something seen earlier"
    )
    return (
        f"Question ({kind}): {json.dumps(question, ensure_ascii=False)}\n"
        f"Evidence strength: {strength}\n"
        f"{describe_frames(frames, language)}"
    )
