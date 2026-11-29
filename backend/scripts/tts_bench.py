"""Measure the ElevenLabs voice (0.9.1): added delay, audio size and credits per answer.

Speaks real answers from an evaluation run (eval/results/*-answers.csv), one at a time, with
the server's own settings (model, voice, format, timeout). Each answer costs credits (about
0.4 per character with eleven_flash_v2_5): the default 10 answers use about 250.

    python -m scripts.tts_bench [-n 10] [--answers <run>-answers.csv]
"""

import argparse
import asyncio
import csv
import statistics
from pathlib import Path

from app.assistant.tts import ElevenLabsTts
from app.core.config import Settings

RESULTS = Path(__file__).resolve().parents[2] / "eval" / "results"


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]


async def main(path: Path, count: int) -> None:
    settings = Settings()
    key = settings.elevenlabs_api_key.get_secret_value()
    if not key:
        raise SystemExit("ELEVENLABS_API_KEY is not set in .env")
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    # alternate English and French answers
    english = [r for r in rows if r["lang"] == "en" and r["answer"]]
    french = [r for r in rows if r["lang"] == "fr" and r["answer"]]
    chosen = [r for pair in zip(english, french, strict=False) for r in pair][:count]
    tts = ElevenLabsTts(
        key,
        settings.elevenlabs_voice_id,
        settings.elevenlabs_model,
        settings.elevenlabs_output_format,
        settings.elevenlabs_timeout_s * 3,  # measure slow calls too, not cut them at 3 s
    )
    results = []
    try:
        for row in chosen:
            speech = await tts.synthesize(row["answer"], row["lang"])
            chars = len(row["answer"])
            results.append((row["lang"], chars, speech.ms, len(speech.audio), speech.credits))
            print(
                f"{row['lang']}  {len(row['answer']):4d} chars  {speech.ms:6.0f} ms  "
                f"{len(speech.audio) / 1024:5.1f} kB  {speech.credits} credits"
            )
    finally:
        await tts.close()
    ms = [r[2] for r in results]
    size = [r[3] for r in results]
    credits = [r[4] or 0 for r in results]
    chars = [r[1] for r in results]
    print(
        f"\n{len(results)} answers, {settings.elevenlabs_model}, "
        f"{settings.elevenlabs_output_format}: "
        f"delay median {statistics.median(ms):.0f} ms, p95 {p95(ms):.0f} ms; "
        f"audio median {statistics.median(size) / 1024:.1f} kB; "
        f"credits {sum(credits)} for {sum(chars)} characters "
        f"({sum(credits) / max(1, sum(chars)):.2f} per character, "
        f"{statistics.median(credits):.0f} per answer)"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    newest = sorted(RESULTS.glob("*-answers.csv"))[-1] if RESULTS.is_dir() else None
    parser.add_argument("--answers", type=Path, default=newest)
    parser.add_argument("-n", type=int, default=10)
    args = parser.parse_args()
    asyncio.run(main(args.answers, args.n))
