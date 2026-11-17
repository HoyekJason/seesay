"""Voice questions without a phone: measure speech-to-text and the whole server chain.

Run from `backend/`:

    # 1. Whisper alone, on this machine (no backend needed): every model given, each clip
    #    `--repeat` times; time per clip and words recognised
    .\\.venv\\Scripts\\python.exe -m scripts.ask_voice stt --folder <clips> --models small base

    # 2. The server chain: POST each clip to /api/questions as the app does (m4a, multipart);
    #    per-step server timings + the round trip on this machine
    .\\.venv\\Scripts\\python.exe -m scripts.ask_voice ask --folder <clips> --base https://localhost:8000

Clips: .wav or .m4a files. A clip `x.wav` may have `x.txt` next to it with the words actually
said (used to count recognised words). WAV clips are converted to the app's format first: AAC
in an .m4a container, mono, 16 kHz, 32 kbit/s (the same settings as mobile/src/lib/voice.ts).

Every `ask` run spends one vision-model request per clip when the backend uses Gemini (it is
printed before anything is sent). If the backend has API_TOKEN set, set the same variable in
this shell. This measures the server on this machine: the phone's recording, upload over Wi-Fi
and speech are measured by the app itself (POST /api/questions/{id}/timings).
"""

import argparse
import io
import os
import re
import statistics
import time
from pathlib import Path

import av
import httpx
import numpy as np

STEP_ORDER = [
    "upload_read",
    "checks",
    "stt_decode",
    "stt",
    "language",
    "route",
    "embed",
    "search",
    "frames",
    "quota",
    "model",
    "safety",
    "store",
    "total",
]


def to_m4a(data: bytes, bitrate: int = 32_000, rate: int = 16_000) -> bytes:
    """Any audio PyAV reads -> AAC mono in an .m4a (MP4) container, like expo-audio records."""
    source = av.open(io.BytesIO(data))
    out_buffer = io.BytesIO()
    out = av.open(out_buffer, "w", format="mp4")
    stream = out.add_stream("aac", rate=rate)
    stream.bit_rate = bitrate
    stream.layout = "mono"
    resampler = av.AudioResampler(format="fltp", layout="mono", rate=rate)
    for frame in source.decode(audio=0):
        for converted in resampler.resample(frame):
            for packet in stream.encode(converted):
                out.mux(packet)
    for converted in resampler.resample(None):
        for packet in stream.encode(converted):
            out.mux(packet)
    for packet in stream.encode(None):
        out.mux(packet)
    out.close()
    source.close()
    return out_buffer.getvalue()


def silence_m4a(seconds: float = 2.0) -> bytes:
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16_000)
        noise = (np.random.default_rng(1).normal(0, 30, int(16_000 * seconds))).astype(np.int16)
        w.writeframes(noise.tobytes())  # near-silence: room noise only
    return to_m4a(buffer.getvalue())


def load_clips(folder: Path, with_silence: bool) -> list[tuple[str, bytes, str | None]]:
    clips = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in {".wav", ".m4a"}:
            continue
        data = path.read_bytes()
        if path.suffix.lower() == ".wav":
            data = to_m4a(data)
        expected_file = path.with_suffix(".txt")
        expected = (
            expected_file.read_text(encoding="utf-8").strip() if expected_file.exists() else None
        )
        clips.append((path.stem, data, expected))
    if with_silence:
        clips.append(("silence_2s", silence_m4a(), ""))
    if not clips:
        raise SystemExit(f"no .wav or .m4a clips in {folder}")
    return clips


def words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


def word_recall(expected: str, got: str) -> float:
    want = words(expected)
    if not want:
        return 1.0 if not words(got) else 0.0
    have = words(got)
    return sum(1 for w in want if w in have) / len(want)


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


# ------------------------------------------------------------------ 1. Whisper alone


def run_stt(args: argparse.Namespace) -> None:
    from app.assistant.stt import WhisperTranscriber
    from app.core.config import REPO_ROOT, get_settings

    settings = get_settings()
    clips = load_clips(args.folder, with_silence=True)
    print(f"{len(clips)} clips, {args.repeat} runs each, {args.threads} threads, beam {args.beam}")
    for name in args.models:
        model_dir = REPO_ROOT / settings.models_dir / f"faster-whisper-{name}"
        start = time.perf_counter()
        transcriber = WhisperTranscriber(
            model_dir, name, settings.device, args.threads, args.beam, 30.0
        )
        load_s = time.perf_counter() - start
        transcriber.transcribe(clips[0][1], "en")  # warm up
        times, recalls, per_audio = [], [], []
        print(f"\n== {name} (loaded in {load_s:.1f} s)")
        for clip, data, expected in clips:
            for run in range(args.repeat):
                language = None if args.detect else "en"
                t = transcriber.transcribe(data, language)
                total = t.decode_ms + t.transcribe_ms
                times.append(total)
                per_audio.append(total / 1000 / max(t.audio_s, 0.1))
                recall = word_recall(expected, t.text) if expected is not None else None
                if recall is not None and run == 0:
                    recalls.append(recall)
                if run == 0:
                    ok = t.understood(settings.stt_min_avg_logprob, settings.stt_max_no_speech_prob)
                    print(
                        f"  {clip:<16} {t.audio_s:4.1f} s audio  {total:7.0f} ms  "
                        f"lang {t.language} p={t.language_probability}"
                        f"  logprob {t.avg_logprob}  no_speech {t.no_speech_prob}  "
                        f"{'understood' if ok else 'NOT understood'}  | {t.text!r}"
                    )
        print(
            f"  -> ms per clip: median {statistics.median(times):.0f}, p95 {pct(times, 0.95):.0f};"
            f" {statistics.median(per_audio):.2f} s per second of audio;"
            f" words recognised {100 * statistics.mean(recalls):.0f} %"
        )


# ------------------------------------------------------------------ 2. the server chain


def run_ask(args: argparse.Namespace) -> None:
    clips = load_clips(args.folder, with_silence=args.silence)
    headers = {}
    token = os.environ.get("API_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(base_url=args.base, verify=False, headers=headers, timeout=60) as client:
        status = client.get("/api/system/status").json()
        print(
            f"backend {status['version']}, provider {status['vision_provider']}, "
            f"Gemini requests today {status.get('gemini_requests_today')}"
        )
        if status["vision_provider"] == "gemini":
            print(f"!! {len(clips)} questions -> up to {len(clips)} Gemini requests")
        steps: dict[str, list[float]] = {}
        wall: list[float] = []
        for clip, data, _expected in clips:
            form = {}
            if args.lang:
                form["lang"] = args.lang
            form["app_lang"] = args.app_lang
            start = time.perf_counter()
            response = client.post(
                "/api/questions",
                data=form,
                files={"audio": (f"{clip}.m4a", data, "audio/mp4")},
            )
            elapsed = (time.perf_counter() - start) * 1000
            if response.status_code != 200:
                print(f"  {clip:<16} HTTP {response.status_code}: {response.text[:200]}")
                continue
            body = response.json()
            wall.append(elapsed)
            for step, ms in body["latency_ms"].items():
                steps.setdefault(step, []).append(ms)
            stt = body.get("stt") or {}
            print(
                f"  {clip:<16} {len(data) / 1000:5.1f} kB  {elapsed:6.0f} ms  "
                f"{body['intent']:<4} {body['language']} {body['status']:<15} "
                f"heard {stt.get('text')!r}  -> {body['answer'][:90]!r}"
            )
            if args.pause:
                time.sleep(args.pause)
    if not wall:
        return
    print("\nstep (ms)          n   median      p95")
    for step in sorted(steps, key=lambda s: STEP_ORDER.index(s) if s in STEP_ORDER else 50):
        values = steps[step]
        print(
            f"  {step:<14} {len(values):>4} "
            f"{statistics.median(values):>8.1f} {pct(values, 0.95):>8.1f}"
        )
    print(
        f"  {'round trip':<14} {len(wall):>4} "
        f"{statistics.median(wall):>8.1f} {pct(wall, 0.95):>8.1f}"
        "   (this machine: no Wi-Fi, no phone)"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    stt = sub.add_parser("stt", help="time Whisper models on the clips")
    stt.add_argument("--folder", type=Path, required=True)
    stt.add_argument("--models", nargs="+", default=["small", "base"])
    stt.add_argument("--repeat", type=int, default=3)
    stt.add_argument("--threads", type=int, default=4)
    stt.add_argument("--beam", type=int, default=1)
    stt.add_argument("--detect", action="store_true", help="let Whisper detect the language")
    ask = sub.add_parser("ask", help="send the clips to POST /api/questions")
    ask.add_argument("--folder", type=Path, required=True)
    ask.add_argument("--base", default="https://localhost:8000")
    ask.add_argument("--lang", choices=["en", "fr"], help="question language (else detected)")
    ask.add_argument("--app-lang", default="en", choices=["en", "fr"])
    ask.add_argument("--silence", action="store_true", help="also send 2 s of room noise")
    ask.add_argument("--pause", type=float, default=0.0, help="seconds between questions")
    args = parser.parse_args()
    run_stt(args) if args.command == "stt" else run_ask(args)


if __name__ == "__main__":
    main()
