"""One real ElevenLabs call (0.9.1). Skipped unless RUN_ELEVENLABS_TESTS=1 and
ELEVENLABS_API_KEY is set: it uses about 15 credits of the free plan's 10,000 per month."""

import asyncio
import os

import pytest

from app.assistant.tts import ElevenLabsTts
from app.core.config import Settings

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_ELEVENLABS_TESTS") != "1",
    reason="real ElevenLabs test: set RUN_ELEVENLABS_TESTS=1",
)


def test_a_short_french_answer_is_spoken() -> None:
    settings = Settings()
    key = settings.elevenlabs_api_key.get_secret_value()
    if not key:
        pytest.skip("ELEVENLABS_API_KEY not set")
    tts = ElevenLabsTts(
        key,
        settings.elevenlabs_voice_id,
        settings.elevenlabs_model,
        settings.elevenlabs_output_format,
        10,
    )

    async def run():
        try:
            return await tts.synthesize("La porte est fermée.", "fr")
        finally:
            await tts.close()

    speech = asyncio.run(run())
    assert speech.mime == "audio/mpeg" and len(speech.audio) > 1000
    assert speech.credits is not None and speech.credits > 0
