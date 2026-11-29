"""VisionLLM interface and providers (gemini, mock). Ollama is out of scope for now."""

import logging

from app.assistant.llm.base import Answer, Context, Evidence, check_blurred
from app.core.config import Settings

logger = logging.getLogger(__name__)


class UnavailableProvider:
    """Used when the configured provider cannot run (Gemini without a key, Ollama not built):
    every question gets the honest "I can't answer right now"."""

    quota_limited = False

    def __init__(self, name: str, reason: str) -> None:
        self.name = name
        self.model: str | None = None
        self.reason = reason

    async def answer(
        self,
        question: str,
        language: str,
        frames: list[Evidence],
        context: Context,
        timeout_s: float | None = None,
    ) -> Answer:
        check_blurred(frames)
        return Answer("", True, self.name, None, ok=False, error=self.reason)


def build_provider(settings: Settings):  # -> VisionLLM
    if settings.vision_provider == "mock":
        from app.assistant.llm.mock import MockProvider

        return MockProvider()
    if settings.vision_provider == "gemini":
        try:
            from app.assistant.llm.gemini import GeminiProvider

            return GeminiProvider(
                settings.gemini_api_key.get_secret_value(),
                settings.gemini_model,
                settings.gemini_timeout_s,
                settings.gemini_thinking_level,
            )
        except Exception as exc:
            logger.error("Gemini provider not available: %s", exc)
            return UnavailableProvider("gemini", "not_configured")
    logger.error("vision provider %r is not implemented", settings.vision_provider)
    return UnavailableProvider(settings.vision_provider, "not_implemented")
