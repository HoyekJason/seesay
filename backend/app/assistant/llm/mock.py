"""Deterministic provider for tests and for running without a Gemini key (VISION_PROVIDER=mock).

It looks only at the OCR text and labels it is given, never at the image, and follows the same
rules: 1-2 sentences, the question's language, "I'm not sure" when the evidence is weak, and
the age of past frames. `reply` forces a fixed answer (tests of the safety filter).
"""

from app.assistant.llm.base import Answer, Context, Evidence, check_blurred
from app.assistant.prompts import NOT_SURE, age_text, variant


class MockProvider:
    name = "mock"
    model: str | None = "mock-1"
    quota_limited = False

    def __init__(self, reply: str | None = None, fail: str | None = None) -> None:
        self.reply = reply
        self.fail = fail  # error type to return instead of an answer
        self.calls: list[tuple[str, str, list[Evidence], Context]] = []

    async def answer(
        self,
        question: str,
        language: str,
        frames: list[Evidence],
        context: Context,
        timeout_s: float | None = None,
    ) -> Answer:
        check_blurred(frames)
        self.calls.append((question, language, frames, context))
        if self.fail:
            return Answer("", True, self.name, self.model, ok=False, error=self.fail)
        if self.reply is not None:
            return Answer(self.reply, False, self.name, self.model)
        return self._describe(language, frames, context)

    def _describe(self, language: str, frames: list[Evidence], context: Context) -> Answer:
        # the first (best-ranked) frame with text, else with objects, else the first one
        best = next(
            (f for f in frames if f.texts), next((f for f in frames if f.labels), frames[0])
        )
        texts = [t.text for t in best.texts]
        labels = list(best.labels)
        uncertain = context.weak_evidence or not (texts or labels)
        language = variant(language, context.extra.get("arabic_style"))
        fr, ar = language == "fr", language.startswith("ar")
        when = "" if best.kind == "live" else f" ({age_text(best.age_s, language)})"
        if texts:
            said = ", ".join(f'"{t}"' for t in texts[:3])
            body = (
                f"النص المكتوب هو {said}{when}."
                if ar
                else f"Le texte lu est {said}{when}."
                if fr
                else f"The text reads {said}{when}."
            )
        elif labels:
            seen = ", ".join(labels[:3])
            body = (
                f"أرى: {seen}{when}."
                if ar
                else f"Je vois : {seen}{when}."
                if fr
                else f"I can see: {seen}{when}."
            )
        else:
            body = (
                f"لا أستطيع تمييز شيء محدد{when}."
                if ar
                else f"Je ne distingue rien de précis{when}."
                if fr
                else f"I can't make out anything specific{when}."
            )
        prefix = f"{NOT_SURE.get(language, NOT_SURE['en'])}. " if uncertain else ""
        # The keeper's name, given as text by the server (0.10.0), comes first.
        keeper = next((f.keeper for f in frames if f.keeper), None)
        if keeper:
            prefix = (
                f"{keeper} أمامك. "
                if ar
                else f"{keeper} est devant vous. "
                if fr
                else f"{keeper} is in front of you. "
            ) + prefix
        return Answer(prefix + body, uncertain, self.name, self.model)
