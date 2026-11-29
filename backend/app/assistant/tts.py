"""Text-to-speech for the spoken answer (0.9.1): ElevenLabs, server side only.

- The answer text AFTER the safety filter is sent (never the question, never a picture).
- Model `ELEVENLABS_MODEL` (default `eleven_flash_v2_5`: the low-latency model that speaks
  English and French, ~75-100 ms model time, 0.5 credit per character list price), voice
  `ELEVENLABS_VOICE_ID` (default the premade voice "Sarah"), `language_code` = the answer's
  language, output `ELEVENLABS_OUTPUT_FORMAT` (default `mp3_22050_32`: small, speech quality).
- At most `ELEVENLABS_TIMEOUT_S` (3 s); no retry. Any error, a timeout or the daily limit gives
  no audio: the app then speaks with its own voice (expo-speech) — the answer is never lost.
- `ELEVENLABS_DAILY_CHAR_LIMIT` (3000): characters sent since local midnight, counted from the
  answers table (`answers.tts_chars`), checked BEFORE each call.
- The credits ElevenLabs charged are read from its `character-cost` response header.
- The API key is read from `.env` only; it never reaches the phone or the dashboard.
"""

import logging
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)

API_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"


@dataclass(frozen=True, slots=True)
class Speech:
    audio: bytes
    mime: str
    credits: int | None  # from ElevenLabs' character-cost header
    ms: float


class TextToSpeech(Protocol):
    name: str

    async def synthesize(self, text: str, language: str) -> Speech:
        """Raises on any failure (the caller falls back to the phone's voice)."""
        ...


class ElevenLabsTts:
    name = "elevenlabs"

    def __init__(
        self, api_key: str, voice_id: str, model: str, output_format: str, timeout_s: float
    ) -> None:
        if not api_key or not voice_id:
            raise ValueError("ELEVENLABS_API_KEY and ELEVENLABS_VOICE_ID must both be set")
        self.model = model
        self._key = api_key
        self._voice = voice_id
        self._format = output_format
        self._client = httpx.AsyncClient(timeout=timeout_s)

    async def synthesize(self, text: str, language: str) -> Speech:
        start = time.perf_counter()
        response = await self._client.post(
            API_URL.format(voice_id=self._voice),
            params={"output_format": self._format},
            headers={"xi-api-key": self._key, "Accept": "audio/mpeg"},
            json={"text": text, "model_id": self.model, "language_code": language},
        )
        if response.status_code != 200:
            raise RuntimeError(f"ElevenLabs answered {response.status_code}")
        if not response.content:
            raise RuntimeError("ElevenLabs sent no audio")
        cost = response.headers.get("character-cost")
        return Speech(
            audio=response.content,
            mime="audio/mpeg",
            credits=int(cost) if cost and cost.isdigit() else None,
            ms=round((time.perf_counter() - start) * 1000, 1),
        )

    async def close(self) -> None:
        await self._client.aclose()


class MockTts:
    """Deterministic, offline: a tiny fake MP3 (tests and runs without a key)."""

    name = "mock"
    model = "mock"

    def __init__(self, fail: str | None = None, delay_s: float = 0.0) -> None:
        self.fail = fail
        self.delay_s = delay_s
        self.calls: list[tuple[str, str]] = []

    async def synthesize(self, text: str, language: str) -> Speech:
        import asyncio

        self.calls.append((text, language))
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if self.fail:
            raise RuntimeError(self.fail)
        return Speech(
            audio=b"ID3" + text.encode()[:32], mime="audio/mpeg", credits=len(text) // 2, ms=1.0
        )


def build_tts(settings) -> TextToSpeech | None:  # settings: app.core.config.Settings
    """ElevenLabs when a key is set, otherwise none (the phone speaks with its own voice)."""
    key = settings.elevenlabs_api_key.get_secret_value()
    if not key:
        return None
    try:
        return ElevenLabsTts(
            key,
            settings.elevenlabs_voice_id,
            settings.elevenlabs_model,
            settings.elevenlabs_output_format,
            settings.elevenlabs_timeout_s,
        )
    except Exception as exc:
        logger.error("ElevenLabs voice not available: %s", exc)
        return None
