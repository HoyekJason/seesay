"""faster-whisper with the real model (base if present, else small): audio decoding limits and
"not understood" on room noise. Skipped when no Whisper model is downloaded."""

import io
import wave

import numpy as np
import pytest

from app.assistant.stt import AudioError, WhisperTranscriber, decode_audio
from app.core.config import REPO_ROOT, Settings
from scripts.ask_voice import to_m4a

settings = Settings(_env_file=None)


def model_dir():
    for name in ("base", "small"):
        folder = REPO_ROOT / settings.models_dir / f"faster-whisper-{name}"
        if (folder / "model.bin").is_file():
            return name, folder
    return None, None


NAME, FOLDER = model_dir()


def wav(samples: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16_000)
        out.writeframes(samples.astype(np.int16).tobytes())
    return buffer.getvalue()


def room_noise(seconds: float) -> np.ndarray:
    return np.random.default_rng(3).normal(0, 30, int(16_000 * seconds))


def test_the_apps_m4a_format_is_decoded_in_memory() -> None:
    samples = decode_audio(to_m4a(wav(room_noise(1.5))), max_seconds=30)
    assert samples.dtype == np.float32 and abs(samples.size / 16_000 - 1.5) < 0.1


@pytest.mark.parametrize(("data", "message"), [(b"", "empty"), (b"not audio at all", "decoded")])
def test_bad_audio_is_refused(data: bytes, message: str) -> None:
    with pytest.raises(AudioError, match=message):
        decode_audio(data, max_seconds=30)


def test_too_long_audio_is_refused() -> None:
    with pytest.raises(AudioError, match="longer than 2 s"):
        decode_audio(wav(room_noise(3)), max_seconds=2)


@pytest.mark.skipif(FOLDER is None, reason="no faster-whisper model in models/weights")
def test_room_noise_is_not_understood() -> None:
    transcriber = WhisperTranscriber(FOLDER, NAME, "cpu", 2, 1, 30)
    result = transcriber.transcribe(to_m4a(wav(room_noise(2))), None)
    assert result.language in ("en", "fr")
    assert not result.understood(settings.stt_min_avg_logprob, settings.stt_max_no_speech_prob)
