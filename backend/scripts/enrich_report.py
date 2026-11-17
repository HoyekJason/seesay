"""Scene photos through the real pipeline and the real enrichment: text read against the text
you listed, objects found, and the time of every step.

Run from `backend/` (no server needed; storage and database are in memory):

    .\\.venv\\Scripts\\python.exe -m scripts.enrich_report
    .\\.venv\\Scripts\\python.exe -m scripts.enrich_report --images some\\folder

Photos: `tests/fixtures/scenes/` (git-ignored) by default, with a `ground_truth.json` next to
them that maps each file name to the texts visible in it:

    {"door.jpg": ["Salle 204", "EXIT"], "poster.jpg": ["Good software takes time"]}

A photo without an entry is still processed; only the comparison is left out. Words are
compared without case and accents. Nothing is stored anywhere.
"""

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path

import cv2
import numpy as np

from app.core.config import Settings
from app.core.events import EventBus
from app.processing.loader import load_detectors, load_enrichers
from app.processing.pipeline import FrameInput, FramePipeline
from app.workers.analysis import AnalysisQueue
from app.workers.enrichment import EnrichmentQueue
from tests.processing.helpers import MemorySink, MemoryStorage
from tests.processing.test_models_real import normalise

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "scenes"


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def load_photo(path: Path, max_side: int) -> np.ndarray:
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise SystemExit(f"cannot read {path}")
    scale = max_side / max(image.shape[:2])
    if scale < 1.0:  # same cap as the live stream (PUBLISH_MAX_SIDE)
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return image


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--images", type=Path, default=DEFAULT_DIR)
    args = parser.parse_args()

    photos = sorted(
        p for p in args.images.glob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png"}
    )
    if not photos:
        raise SystemExit(f"no photos in {args.images}")
    truth_file = args.images / "ground_truth.json"
    truth = json.loads(truth_file.read_text(encoding="utf-8")) if truth_file.is_file() else {}

    settings = Settings(_env_file=None)
    detectors = load_detectors(settings)
    enrichers = load_enrichers(settings)
    print(f"models: {detectors.loaded() | enrichers.loaded()}  device: {settings.device}")
    if not detectors.ready:
        raise SystemExit(f"detectors not loaded: {detectors.errors}")

    storage, sink, bus = MemoryStorage(), MemorySink(), EventBus()
    enrichment = EnrichmentQueue(enrichers.reader, enrichers.embedder, sink, bus, 64)
    enrichment.start()
    pipeline = FramePipeline(
        settings, detectors, storage, sink, bus, AnalysisQueue(1, 8), enrichment
    )

    import uuid
    from datetime import UTC, datetime

    session = uuid.uuid4()
    results = []
    for photo in photos:
        image = load_photo(photo, settings.publish_max_side)
        started = time.perf_counter()
        result = await pipeline.ingest(
            FrameInput(session_id=session, captured_at=datetime.now(UTC), image=image)
        )
        results.append((photo, image.shape, result, (time.perf_counter() - started) * 1000))
    while enrichment.processed + enrichment.skipped < sum(r[2].stored for r in results):  # noqa: ASYNC110
        await asyncio.sleep(0.05)
    await enrichment.stop()

    by_frame = {e["frame_id"]: e for e in sink.enrichments}
    found_total = wanted_total = 0
    print()
    for photo, shape, result, _ms in results:
        print(f"=== {photo.name}  ({shape[1]}x{shape[0]})")
        if not result.stored:
            print(f"  not stored: {result.reason}")
            continue
        frame = result.frame
        enriched = by_frame.get(frame.id, {"texts": [], "embedding": None, "informative": None})
        read = [(line.text, line.confidence) for line in enriched["texts"]]
        labels = sorted({f"{o.label} {o.confidence:.2f}" for o in frame.objects})
        print(f"  enhanced: {frame.enhanced}   regions blurred: {frame.faces_blurred}")
        print(f"  objects: {', '.join(labels) or 'none'}")
        print("  text read: " + ("; ".join(f"{t!r} ({c:.2f})" for t, c in read) or "none"))
        expected = truth.get(photo.name)
        if expected:
            seen = set(normalise(" ".join(t for t, _ in read)).split())
            wanted = [word for line in expected for word in normalise(line).split()]
            hit = [word for word in wanted if word in seen]
            missed = [word for word in wanted if word not in seen]
            found_total += len(hit)
            wanted_total += len(wanted)
            print(f"  expected:  {expected}")
            print(
                f"  words found: {len(hit)}/{len(wanted)}"
                + (f"   missed: {missed}" if missed else "")
            )
        else:
            print("  expected:  (no entry in ground_truth.json)")
        print(
            f"  informative: {enriched['informative']}   "
            f"embedding: {'yes' if enriched['embedding'] else 'no'}"
        )

    if wanted_total:
        share = 100 * found_total / wanted_total
        print(f"\nall photos: {found_total}/{wanted_total} expected words read ({share:.0f} %)")

    steps: dict[str, list[float]] = {}
    for event in sink.events:
        if event.duration_ms is not None and event.kept:
            steps.setdefault(event.step, []).append(event.duration_ms)
    print("\nstep (ms)                  n   median      p95")
    for name, values in steps.items():
        median, p95 = statistics.median(values), pct(values, 0.95)
        print(f"  {name:<20} {len(values):>5} {median:>8.1f} {p95:>8.1f}")
    stage1 = {
        "decode",
        "quality",
        "faces",
        "persons",
        "reuse",
        "enhance",
        "blur",
        "encode",
        "recheck",
    }
    per_frame_1 = sum(statistics.median(v) for k, v in steps.items() if k in stage1)
    per_frame_2 = sum(statistics.median(v) for k, v in steps.items() if k in {"ocr", "embedding"})
    print(
        f"\nper stored frame (sum of step medians): stage 1 about {per_frame_1:.0f} ms, "
        f"enrichment about {per_frame_2:.0f} ms"
    )
    print(
        "(stage 1 here runs its own face and object detection; in the live system the live\n"
        " filter's result is reused, so stage 1 is mostly the re-check.)"
    )


if __name__ == "__main__":
    asyncio.run(main())
