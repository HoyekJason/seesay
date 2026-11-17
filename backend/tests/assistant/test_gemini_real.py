"""ONE real Gemini request — uses the free-tier quota, so it only runs when asked:

    $env:RUN_GEMINI_TESTS = "1"   (and GEMINI_API_KEY + GEMINI_MODEL in .env)
    .\\.venv\\Scripts\\python.exe -m pytest -q tests/assistant/test_gemini_real.py

Routine test runs skip it. It sends one blurred-by-construction picture (no person in it: a
drawn sign) and checks that the reply passes through the same parsing as the app.
"""

import asyncio
import os
from datetime import UTC, datetime

import cv2
import numpy as np
import pytest

from app.assistant.llm.base import BlurredJpeg, Context, Evidence
from app.assistant.safety import filter_answer
from app.core.config import Settings

settings = Settings()
pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_GEMINI_TESTS") != "1"
    or not settings.gemini_api_key.get_secret_value()
    or not settings.gemini_model,
    reason="real Gemini test: set RUN_GEMINI_TESTS=1 and GEMINI_API_KEY / GEMINI_MODEL",
)


def sign(text: str) -> bytes:
    image = np.full((360, 640, 3), 235, np.uint8)
    cv2.putText(image, text, (60, 220), cv2.FONT_HERSHEY_SIMPLEX, 4, (20, 20, 20), 10)
    return cv2.imencode(".jpg", image)[1].tobytes()


def test_one_real_gemini_request_reads_a_sign() -> None:
    from app.assistant.llm.gemini import GeminiProvider

    provider = GeminiProvider(
        settings.gemini_api_key.get_secret_value(), settings.gemini_model, timeout_s=10
    )
    frame = Evidence(
        image=BlurredJpeg.from_stored(sign("EXIT 12")),  # a drawing: nothing to blur
        kind="stored",
        captured_at=datetime.now(UTC),
        age_s=90,
    )
    answer = asyncio.run(
        provider.answer(
            "What was written on the sign earlier?", "en", [frame], Context("past", False)
        )
    )
    assert answer.ok, answer.error
    assert answer.requested and answer.model == settings.gemini_model
    assert "EXIT" in answer.text.upper()
    assert filter_answer(answer.text, "en").text  # the filter always leaves something to say
