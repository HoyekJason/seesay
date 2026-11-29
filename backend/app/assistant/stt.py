"""Speech-to-text with faster-whisper (CTranslate2), English and French.

- Model from WHISPER_MODEL ("small" or "base"; folder `faster-whisper-<name>` under MODELS_DIR,
  fetched by models/download_models.py). Fully offline. DEVICE honoured: int8 on the CPU,
  float16 on CUDA.
- Language: when the app knows it, it is passed to Whisper. Otherwise Whisper detects it; if it
  detects neither English nor French, the more likely of the two is used and the audio is
  transcribed again in that language (Arabic and others are out of scope). The detected
  language then chooses the answer's language.
- The audio (.m4a / AAC from expo-audio, or any format PyAV reads) is decoded in memory and
  never written anywhere; only the transcript is stored.
- Confidence: a transcript counts as "not understood" when it is empty, when the mean
  log-probability of its tokens is below STT_MIN_AVG_LOGPROB, or when Whisper's own
  no-speech probability is above STT_MAX_NO_SPEECH_PROB. The assistant then says
  "I didn't catch that" without calling the vision model.

- Hints (0.8.1): a few typical questions are given to Whisper as context before the audio
  (faster-whisper `hotwords`, STT_HINTS_EN / STT_HINTS_FR), only in the question's language.
  When the language is not given, it is detected first (`detect_language`) and the audio is
  then transcribed in that language with its hints. They make "pass" / "is" likelier than
  "press" / "in".

Blocking, CPU/GPU-bound code: call it from a worker thread. One transcription at a time.
"""

import io
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

SUPPORTED = ("en", "fr")
SAMPLE_RATE = 16_000
REQUIRED_FILES = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")


class AudioError(ValueError):
    """The audio could not be decoded, is empty or is too long."""


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    language: str  # en | fr
    language_probability: float | None  # None when the language was given by the app
    language_given: bool
    avg_logprob: float | None  # mean over the segments, weighted by length
    no_speech_prob: float | None  # highest over the segments
    audio_s: float
    decode_ms: float
    transcribe_ms: float

    def understood(self, min_avg_logprob: float, max_no_speech_prob: float) -> bool:
        if not self.text.strip():
            return False
        if self.avg_logprob is not None and self.avg_logprob < min_avg_logprob:
            return False
        return self.no_speech_prob is None or self.no_speech_prob <= max_no_speech_prob


class Transcriber(Protocol):
    model_name: str

    def transcribe(self, audio: bytes, language: str | None) -> Transcript:
        """MUST raise AudioError for audio that cannot be decoded, is empty or too long."""
        ...


def decode_audio(data: bytes, max_seconds: float) -> np.ndarray:
    """Any container PyAV reads (m4a/AAC, wav, ...) → mono float32 at 16 kHz, in memory."""
    if not data:
        raise AudioError("empty audio")
    from faster_whisper.audio import decode_audio as fw_decode

    try:
        samples = fw_decode(io.BytesIO(data), sampling_rate=SAMPLE_RATE)
    except Exception as exc:
        raise AudioError(f"audio could not be decoded: {type(exc).__name__}") from exc
    if samples.size == 0:
        raise AudioError("no audio samples")
    if samples.size > max_seconds * SAMPLE_RATE:
        raise AudioError(f"audio longer than {max_seconds:g} s")
    return samples


class WhisperTranscriber:
    def __init__(
        self,
        model_dir: Path,
        model_name: str,
        device: str,
        threads: int,
        beam_size: int,
        max_audio_s: float,
        hints: dict[str, str] | None = None,
    ) -> None:
        missing = [name for name in REQUIRED_FILES if not (model_dir / name).is_file()]
        if missing:
            raise FileNotFoundError(f"faster-whisper model not found in {model_dir}: {missing}")
        from faster_whisper import WhisperModel  # heavy import

        self._model = WhisperModel(
            str(model_dir),
            device=device,
            compute_type="float16" if device == "cuda" else "int8",
            cpu_threads=threads,
            local_files_only=True,
        )
        self.model_name = model_name
        self._beam_size = beam_size
        self._max_audio_s = max_audio_s
        self._hints = {lang: text.strip() for lang, text in (hints or {}).items() if text.strip()}
        self._lock = threading.Lock()  # one transcription at a time

    def transcribe(self, audio: bytes, language: str | None) -> Transcript:
        start = time.perf_counter()
        samples = decode_audio(audio, self._max_audio_s)
        decode_ms = (time.perf_counter() - start) * 1000
        given = language in SUPPORTED
        with self._lock:
            start = time.perf_counter()
            if not given and self._hints:
                # Hints are in one language: detect first, then transcribe in that language
                # with its own hints. Mixed English + French hints made Whisper write some
                # English questions in French (Nov 26).
                detected, probability, all_probs = self._model.detect_language(
                    samples, vad_filter=True
                )
                if detected not in SUPPORTED:
                    probs = dict(all_probs or [])
                    detected = max(SUPPORTED, key=lambda code: probs.get(code, 0.0))
                    probability = probs.get(detected)
                text, info, avg, no_speech = self._run(samples, detected)
            else:
                text, info, avg, no_speech = self._run(samples, language if given else None)
                detected, probability = info.language, info.language_probability
            if not given and detected not in SUPPORTED:
                # Out of scope language detected: use the more likely of English and French.
                probs = dict(info.all_language_probs or [])
                detected = max(SUPPORTED, key=lambda code: probs.get(code, 0.0))
                probability = probs.get(detected)
                text, info, avg, no_speech = self._run(samples, detected)
            transcribe_ms = (time.perf_counter() - start) * 1000
        return Transcript(
            text=text,
            language=language if given else detected,  # type: ignore[arg-type]
            language_probability=None if given else _round(probability),
            language_given=given,
            avg_logprob=_round(avg),
            no_speech_prob=_round(no_speech),
            audio_s=round(samples.size / SAMPLE_RATE, 2),
            decode_ms=round(decode_ms, 1),
            transcribe_ms=round(transcribe_ms, 1),
        )

    def hints_for(self, language: str | None) -> str | None:
        """The hint text for that language; none while the language is unknown."""
        return None if language is None else self._hints.get(language)

    def _run(self, samples: np.ndarray, language: str | None):
        segments, info = self._model.transcribe(
            samples,
            language=language,
            hotwords=self.hints_for(language),
            beam_size=self._beam_size,
            vad_filter=True,  # drops silence before and after the question
            condition_on_previous_text=False,
        )
        parts = list(segments)  # the generator does the work
        text = " ".join(part.text.strip() for part in parts).strip()
        weights = [max(part.end - part.start, 0.01) for part in parts]
        avg = float(np.average([p.avg_logprob for p in parts], weights=weights)) if parts else None
        no_speech = max((p.no_speech_prob for p in parts), default=None)
        return text, info, avg, no_speech


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 3)
