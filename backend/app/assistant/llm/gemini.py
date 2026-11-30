"""Gemini (google-genai SDK). Model from GEMINI_MODEL; key from GEMINI_API_KEY (never in git).

- One request per call: the SDK's own retries are switched off (attempts=1), and a 429 is never
  retried. The question service may call once more after a 503 (Google overloaded), within the
  time left and the quota (assistant/service.py). The quota is checked before every call.
- Timeout: GEMINI_TIMEOUT_S (10 s) in the SDK and around the call.
- Any error (429, timeout, server error, unreadable reply) returns ok=False with the error
  type; the caller then says "I can't answer right now". This method never raises.
- Free tier: Google may use prompts, so only BLURRED images are sent (`check_blurred`).
"""

import asyncio
import json
import logging

from app.assistant.llm.base import Answer, Context, Evidence, check_blurred
from app.assistant.prompts import system_instruction, user_prompt, variant

logger = logging.getLogger(__name__)


class GeminiProvider:
    name = "gemini"
    quota_limited = True

    def __init__(
        self, api_key: str, model: str, timeout_s: float, thinking_level: str = ""
    ) -> None:
        if not api_key or not model:
            raise ValueError("GEMINI_API_KEY and GEMINI_MODEL must both be set")
        from google import genai
        from google.genai import types

        self._types = types
        self.model = model
        self._timeout_s = timeout_s
        # GEMINI_THINKING_LEVEL: how long the model may think first ("" = the model decides).
        self._thinking = (
            types.ThinkingConfig(thinking_level=types.ThinkingLevel(thinking_level.upper()))
            if thinking_level
            else None
        )
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=int(timeout_s * 1000),  # milliseconds
                retry_options=types.HttpRetryOptions(attempts=1),  # no retries, not even on 429
            ),
        )

    async def answer(
        self,
        question: str,
        language: str,
        frames: list[Evidence],
        context: Context,
        timeout_s: float | None = None,
    ) -> Answer:
        check_blurred(frames)  # rule 3: raises before anything is sent
        types = self._types
        # Arabic style (0.13.2): Lebanese wording when the phone asks for it
        language = variant(language, context.extra.get("arabic_style"))
        parts = [types.Part.from_text(text=user_prompt(question, language, frames, context))]
        parts += [
            types.Part.from_bytes(data=bytes(f.image), mime_type="image/jpeg") for f in frames
        ]
        config = types.GenerateContentConfig(
            system_instruction=system_instruction(language),
            response_mime_type="application/json",
            temperature=0.2,
            thinking_config=self._thinking,
        )
        try:
            async with asyncio.timeout(min(timeout_s or self._timeout_s, self._timeout_s)):
                response = await self._client.aio.models.generate_content(
                    model=self.model,
                    contents=[types.Content(role="user", parts=parts)],
                    config=config,
                )
        except TimeoutError:
            return self._failed("timeout")
        except Exception as exc:
            return self._failed(_error_type(exc), exc)
        try:
            data = json.loads(response.text or "")
            text = str(data["answer"]).strip()
            if not text:
                raise ValueError("empty answer")
            uncertain = bool(data.get("uncertain", False))
        except Exception as exc:
            return self._failed("bad_reply", exc)
        return Answer(text, uncertain, self.name, self.model, requested=True)

    def _failed(self, error: str, exc: Exception | None = None) -> Answer:
        logger.warning("Gemini request failed: %s %s", error, exc or "")
        return Answer("", True, self.name, self.model, ok=False, error=error, requested=True)


def _error_type(exc: Exception) -> str:
    code = getattr(exc, "code", None)
    if code == 429:
        return "rate_limited"
    if isinstance(code, int):
        return f"http_{code}"
    name = type(exc).__name__
    return "timeout" if "Timeout" in name else name
