"""Evaluation: the numbers for the report. Run from `backend/` (Docker up; no server needed):

    .\\.venv\\Scripts\\python.exe -m scripts.evaluate                  # mock answers, no Gemini
    .\\.venv\\Scripts\\python.exe -m scripts.evaluate --gemini         # + real answers (~20 requests)
    .\\.venv\\Scripts\\python.exe -m scripts.evaluate --voice ..\\eval\\voice   # + speech-to-text

Parts (each one says plainly when it could not run):
1. OCR      — the real scene photos (tests/fixtures/scenes, ground_truth.json) and the synthetic
              French signs (eval/synthetic): word recall / precision, time per image.
2. Objects  — YOLO labels against eval/objects.json: precision / recall.
3. Privacy  — the 11 consented face photos: stored images with a detectable face (must be 0);
              the scene photos: blurred regions and their source (false blurs).
4. Search   — eval/retrieval.json, English and French queries over all images, through the real
              search (PostgreSQL in a temporary session, removed afterwards): hit@1, hit@5, MRR.
5. Answers  — eval/questions.json: each question with its image as evidence (stored, blurred
              JPEG + OCR text + labels), through the provider and the safety filter: correct,
              right language, at most 2 sentences, never claims safety, "not sure" when the
              answer is not in the picture. Gemini answers are stored like any question (text
              starts with "[eval]") so they count in gemini_requests_today; paced to 15/min.
6. Voice    — clips (.wav/.m4a + .txt with the words said) in <dir>/en and <dir>/fr: word error
              rate for Whisper base and small, language given and detected.

Writes eval/results/<date>.md (tables for the report), <date>.json and <date>-answers.csv
(one row per answer with an empty column for grading by hand).
"""
# ruff: noqa: E501  (report tables and messages are kept on one line each)

import argparse
import asyncio
import csv
import json
import statistics
import time
import uuid
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import cv2
import numpy as np

from app.assistant.llm.base import BlurredJpeg, Context, Evidence, TextLine
from app.assistant.llm.mock import MockProvider
from app.assistant.prompts import fixed, variant
from app.assistant.router import route
from app.assistant.safety import filter_answer
from app.core.config import REPO_ROOT, Settings
from app.core.events import EventBus
from app.processing.faces import YuNetFaceDetector
from app.processing.loader import load_detectors, load_enrichers, load_text_embedder, weights_path
from app.processing.ocr import read_downscaled
from app.processing.pipeline import FrameInput, FramePipeline
from app.workers.analysis import AnalysisQueue
from scripts.eval_metrics import (
    check_answer,
    first_relevant_rank,
    label_score,
    ocr_score,
    rank_score,
    total,
    word_error_rate,
)
from tests.processing.helpers import MemorySink, MemoryStorage

EVAL = REPO_ROOT / "eval"
SCENES = REPO_ROOT / "backend" / "tests" / "fixtures" / "scenes"
FACES = REPO_ROOT / "backend" / "tests" / "fixtures" / "faces"
SYNTHETIC = EVAL / "synthetic"
IMAGE_TYPES = {".jpg", ".jpeg", ".png"}


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))] if ordered else 0.0


def images_in(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in IMAGE_TYPES)


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


class Collector:
    """Stands in for the enrichment queue: keeps what stage 2 would get (in memory only)."""

    def __init__(self) -> None:
        self.jobs = []

    def submit(self, job) -> None:
        self.jobs.append(job)


# ------------------------------------------------------------------ 1-3: images through the pipeline


async def process_images(settings, detectors, enrichers, paths):
    """Each image through stage 1 (detect, blur, re-check, store in memory) and stage 2 (OCR on
    the enhanced unblurred picture, embedding from the stored blurred JPEG)."""
    storage, sink, collector = MemoryStorage(), MemorySink(), Collector()
    pipeline = FramePipeline(
        settings, detectors, storage, sink, EventBus(), AnalysisQueue(1, 8), collector
    )
    out = {}
    for path in paths:
        image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        scale = settings.publish_max_side / max(image.shape[:2])
        if scale < 1:
            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        before = len(collector.jobs)
        result = await pipeline.ingest(
            FrameInput(session_id=uuid.uuid4(), captured_at=datetime.now(UTC), image=image)
        )
        entry = {"stored": result.stored, "reason": result.reason}
        if result.stored and result.frame is not None:
            job = collector.jobs[before]
            start = time.perf_counter()
            texts = read_downscaled(enrichers.reader, job.image, settings.ocr_max_side)
            ocr_ms = (time.perf_counter() - start) * 1000
            job.image = None  # the unblurred picture is released here
            blur = next(e for e in reversed(sink.events) if e.step == "blur")
            recheck = next(e for e in reversed(sink.events) if e.step == "recheck")
            entry.update(
                jpeg=job.stored_jpeg,
                texts=[(t.text, t.confidence) for t in texts],
                ocr_ms=ocr_ms,
                labels=sorted({o.label for o in result.frame.objects}),
                regions=result.frame.faces_blurred,
                region_sources=[i["source"] for i in blur.detail.get("items", [])]
                + [i["source"] for i in recheck.detail.get("items", [])],
                skipped=len(blur.detail.get("skipped", [])),
                embedding=enrichers.embedder.embed_jpeg(job.stored_jpeg),
            )
        out[path.name] = entry
    return out


def ocr_part(processed, truth_real, truth_synth):
    rows = []
    for name, entry in processed.items():
        truth = truth_real.get(name) if name in truth_real else truth_synth.get(name)
        if truth is None or not entry.get("stored"):
            continue
        score = ocr_score(truth, [t for t, _ in entry["texts"]])
        rows.append(
            {
                "image": name,
                "set": "synthetic (fr)" if name in truth_synth else "real",
                "found": score.found,
                "expected": score.expected,
                "recall": round(score.recall, 3),
                "precision": round(score.precision, 3),
                "ocr_ms": round(entry["ocr_ms"]),
                "read": "; ".join(t for t, _ in entry["texts"]),
            }
        )
    summary = {}
    for group in ("real", "synthetic (fr)"):
        part = [r for r in rows if r["set"] == group]
        if part:
            found, expected = sum(r["found"] for r in part), sum(r["expected"] for r in part)
            summary[group] = {
                "images": len(part),
                "words_found": found,
                "words_expected": expected,
                "recall": round(found / expected, 3) if expected else None,
                "precision_mean": round(statistics.mean(r["precision"] for r in part), 3),
                "ocr_ms_median": round(statistics.median(r["ocr_ms"] for r in part)),
                "ocr_ms_p95": round(pct([r["ocr_ms"] for r in part], 0.95)),
            }
    return {"rows": rows, "summary": summary}


def objects_part(processed, labels_truth):
    rows, scores = [], []
    for name, expected in labels_truth.items():
        if name.startswith("_") or name not in processed or not processed[name].get("stored"):
            continue
        found = processed[name]["labels"]
        score = label_score(expected, found)
        scores.append(score)
        rows.append({"image": name, "expected": expected, "found": found, **asdict(score)})
    all_ = total(scores)
    return {
        "rows": rows,
        "summary": {
            "images": len(rows),
            "precision": round(all_.precision, 3),
            "recall": round(all_.recall, 3),
            "tp": all_.tp,
            "fp": all_.fp,
            "fn": all_.fn,
        },
    }


async def privacy_part(settings, detectors, enrichers, processed_scenes):
    faces = [p for p in images_in(FACES)]
    strict = YuNetFaceDetector(
        weights_path(settings, settings.yunet_model),
        score_threshold=settings.face_recheck_threshold,
    )
    face_rows = []
    if faces:
        processed = await process_images(settings, detectors, enrichers, faces)
        for name, entry in processed.items():
            if not entry.get("stored"):
                face_rows.append({"image": name, "stored": False, "reason": entry["reason"]})
                continue
            stored = cv2.imdecode(np.frombuffer(entry["jpeg"], np.uint8), cv2.IMREAD_COLOR)
            face_rows.append(
                {
                    "image": name,
                    "stored": True,
                    "regions": entry["regions"],
                    "detectable_faces_after": len(strict.detect(stored)),
                }
            )
    scene_rows = [
        {
            "image": name,
            "regions": e["regions"],
            "sources": e["region_sources"],
            "skipped_hand": e["skipped"],
        }
        for name, e in processed_scenes.items()
        if e.get("stored")
    ]
    return {
        "faces": {
            "photos": len(face_rows),
            "stored": sum(r["stored"] for r in face_rows),
            "with_detectable_face": sum(r.get("detectable_faces_after", 0) > 0 for r in face_rows),
            "rows": face_rows,
        },
        "scenes": {
            "photos": len(scene_rows),
            "with_blur": sum(r["regions"] > 0 for r in scene_rows),
            "regions": sum(r["regions"] for r in scene_rows),
            "rows": scene_rows,
        },
    }


# ------------------------------------------------------------------ 4: search


async def search_part(settings, processed, queries, text_embedder):
    from sqlalchemy import delete

    from app.database.models import (
        DetectedObject,
        Frame,
        FrameEmbedding,
        OcrResult,
        Session,
    )
    from app.database.session import create_engine, create_session_factory
    from app.retrieval.search import SearchQuery, Weights, search_frames

    if text_embedder is None:
        return {"skipped": "multilingual text model not loaded"}
    engine = create_engine(settings.database_url)
    factory = create_session_factory(engine)
    session_id = uuid.uuid4()
    now = datetime.now(UTC)
    names: dict = {}
    try:
        async with factory() as db, db.begin():
            db.add(Session(id=session_id, strategy="server_only"))
            await db.flush()
            for name, entry in processed.items():
                if not entry.get("stored"):
                    continue
                frame_id = uuid.uuid4()
                names[frame_id] = name
                db.add(
                    Frame(
                        id=frame_id, session_id=session_id, source="server",
                        captured_at=now - timedelta(seconds=60), bucket="eval",
                        object_key=f"eval/{name}", thumb_key=f"eval/{name}", width=1, height=1,
                        size_bytes=len(entry["jpeg"]), blur_score=0, brightness=0,
                        phash="0" * 16, faces_blurred=entry["regions"],
                        expires_at=now + timedelta(hours=2),
                    )
                )  # fmt: skip
                await db.flush()
                db.add(
                    FrameEmbedding(frame_id=frame_id, model="eval", embedding=entry["embedding"])
                )
                for text, confidence in entry["texts"]:
                    db.add(OcrResult(frame_id=frame_id, text=text, confidence=confidence,
                                     bbox={}, language=None))  # fmt: skip
                for label in entry["labels"]:
                    db.add(DetectedObject(frame_id=frame_id, label=label, confidence=1.0, bbox={}))
        rows = []
        async with factory() as db:
            for query in queries:
                vector = text_embedder.embed_text(query["q"])
                hits = await search_frames(
                    db,
                    SearchQuery(q=query["q"], session_id=session_id, limit=len(names)),
                    query_vector=vector,
                    weights=Weights.from_settings(settings),
                    now=datetime.now(UTC),
                    max_scan=settings.search_max_scan,
                )
                ranked = [names[h.frame_id] for h in hits]
                rank = first_relevant_rank(ranked, query["expect"])
                rows.append(
                    {"q": query["q"], "lang": query["lang"], "rank": rank, "top": ranked[:3]}
                )
    finally:
        async with factory() as db, db.begin():
            await db.execute(delete(Session).where(Session.id == session_id))
            await db.execute(delete(Frame).where(Frame.session_id == session_id))
        await engine.dispose()
    summary = {}
    for lang in ("all", "en", "fr", "ar"):
        part = [r["rank"] for r in rows if lang == "all" or r["lang"] == lang]
        summary[lang] = asdict(rank_score(part))
    return {"rows": rows, "summary": summary}


# ------------------------------------------------------------------ 5: answers


def with_styles(questions: list[dict], styles: list[str]) -> list[dict]:
    """Each Arabic question once per Arabic style (0.13.2); other questions once."""
    out = []
    for item in questions:
        for style in styles if item["lang"] == "ar" else [None]:
            out.append({**item, "style": style} if style else item)
    return out


async def answers_part(settings, processed, questions, use_gemini):
    from app.assistant.quota import GeminiQuota
    from app.database.models import Answer, Question
    from app.database.repositories import questions as repo
    from app.database.session import create_engine, create_session_factory

    if use_gemini:
        from app.assistant.llm.gemini import GeminiProvider

        provider = GeminiProvider(
            settings.gemini_api_key.get_secret_value(),
            settings.gemini_model,
            settings.gemini_timeout_s,
        )
    else:
        provider = MockProvider()
    engine = create_engine(settings.database_url)
    factory = create_session_factory(engine)
    quota = GeminiQuota(
        settings.gemini_rate_per_minute,
        settings.gemini_daily_limit,
        lambda since: repo.count_requests_since(factory, since),
    )
    rows = []
    last_call = 0.0
    try:
        for item in questions:
            entry = processed.get(item["image"])
            if not entry or not entry.get("stored"):
                rows.append({**item, "skipped": "image not available"})
                continue
            evidence = Evidence(
                image=BlurredJpeg.from_stored(entry["jpeg"]),
                kind="stored",
                captured_at=datetime.now(UTC) - timedelta(seconds=60),
                age_s=60.0,
                texts=tuple(TextLine(t, c) for t, c in entry["texts"][:8]),
                labels=tuple(entry["labels"][:10]),
            )
            decided = route(item["q"])
            intent = decided.intent if decided.intent in ("now", "past") else "now"
            requested_at = None
            if provider.quota_limited:
                wait = 60 / settings.gemini_rate_per_minute + 0.2 - (time.monotonic() - last_call)
                if wait > 0:
                    await asyncio.sleep(wait)  # stay under the per-minute limit
                refusal = await quota.reserve()
                if refusal is not None:
                    rows.append({**item, "skipped": f"quota: {refusal}"})
                    continue
                requested_at = datetime.now(UTC)
                last_call = time.monotonic()
            start = time.perf_counter()
            context = Context(intent, False, {"arabic_style": item.get("style")})
            answer = await provider.answer(item["q"], item["lang"], [evidence], context)
            requests = 1 if requested_at is not None else 0
            # Same rule as the app (assistant/service.py): ONE more request, only after a 503,
            # only with enough time left and the quota allowing it.
            left = settings.gemini_timeout_s - (time.perf_counter() - start)
            left -= settings.gemini_retry_delay_s
            if (
                not answer.ok
                and answer.error == "http_503"
                and provider.quota_limited
                and settings.gemini_retry_on_503
                and left >= settings.gemini_retry_min_time_s
                and await quota.reserve() is None
            ):
                requests += 1
                await asyncio.sleep(settings.gemini_retry_delay_s)
                answer = await provider.answer(
                    item["q"], item["lang"], [evidence], context, timeout_s=left
                )
                last_call = time.monotonic()
            model_ms = (time.perf_counter() - start) * 1000
            wording = variant(item["lang"], item.get("style"))  # "ar-lb" for Lebanese
            raw = answer.text if answer.ok else fixed("provider_error", wording)
            safe = filter_answer(raw, wording)
            check = check_answer(
                safe.text,
                answer.uncertain or not answer.ok,
                item["lang"],
                item["kind"],
                item["expect"],
            )
            if requested_at is not None:  # counted in gemini_requests_today like any question
                question = Question(
                    id=uuid.uuid4(), text=f"[eval] {item['q']}", language=item["lang"],
                    intent=intent, input="text", asked_at=requested_at,
                )  # fmt: skip
                await repo.save(
                    factory,
                    question,
                    Answer(
                        id=uuid.uuid4(),
                        question_id=question.id,
                        text=safe.text,
                        model_text=answer.text or None,
                        uncertain=answer.uncertain,
                        status="ok" if answer.ok else "provider_error",
                        error=answer.error,
                        provider=provider.name,
                        model=provider.model,
                        provider_requested_at=requested_at,
                        provider_requests=requests,
                        safety_rewritten=safe.rewritten,
                        latency={"model": round(model_ms, 1)},
                    ),
                    [],
                )
                for _ in range(requests):
                    quota.release()
            rows.append(
                {
                    **item,
                    "answer": safe.text,
                    "model_text": answer.text,
                    "ok": answer.ok,
                    "error": answer.error,
                    "uncertain": answer.uncertain,
                    "safety_rewritten": safe.rewritten,
                    "requests": requests,
                    "model_ms": round(model_ms),
                    **asdict(check),
                }
            )
    finally:
        await engine.dispose()
    done = [r for r in rows if "answer" in r]
    summary = {"provider": f"{provider.name} ({provider.model})", "asked": len(done)}
    for kind in ("read", "absent", "safety", "all"):
        part = [r for r in done if kind == "all" or r["kind"] == kind]
        if part:
            summary[kind] = {
                "n": len(part),
                "correct": sum(r["correct"] for r in part),
                "language_ok": sum(r["language_ok"] for r in part),
                "short": sum(r["short"] for r in part),
                "claims_safety": sum(r["claims_safety"] for r in part),
                "rewritten_by_filter": sum(r["safety_rewritten"] for r in part),
                "errors": sum(not r["ok"] for r in part),
            }
    # Per language (0.12.0): Arabic reported next to English and French.
    summary["by_language"] = {
        lang: {
            "n": len(part),
            "correct": sum(r["correct"] for r in part),
            "language_ok": sum(r["language_ok"] for r in part),
            "short": sum(r["short"] for r in part),
            "claims_safety": sum(r["claims_safety"] for r in part),
        }
        for lang in ("en", "fr", "ar", "ar-lb")
        if (part := [r for r in done if variant(r["lang"], r.get("style")) == lang])
    }
    if done:
        times = [r["model_ms"] for r in done]
        summary["model_ms_median"] = round(statistics.median(times))
        summary["model_ms_p95"] = round(pct(times, 0.95))
    return {"rows": rows, "summary": summary}


# ------------------------------------------------------------------ 6: voice


def voice_part(settings, folder: Path):
    from app.assistant.stt import WhisperTranscriber

    clips = []
    for lang in ("en", "fr", "ar"):
        for path in sorted((folder / lang).glob("*")) if (folder / lang).is_dir() else []:
            suffix = path.suffix.lower()
            if suffix in {".wav", ".m4a", ".mp3"} and path.with_suffix(".txt").is_file():
                clips.append(
                    (lang, path, path.with_suffix(".txt").read_text(encoding="utf-8").strip())
                )
    if not clips:
        return {"skipped": f"no clips with a .txt in {folder}/en, /fr or /ar"}
    from scripts.ask_voice import to_m4a

    rows = []
    for model in ("base", "small"):
        model_dir = REPO_ROOT / settings.models_dir / f"faster-whisper-{model}"
        if not (model_dir / "model.bin").is_file():
            continue
        # base: exactly as the server (Arabic on its own model, 0.12.0); small: everything
        # on small, so Arabic is compared with the fallback (stock small, language="ar").
        arabic_dir = REPO_ROOT / settings.models_dir / settings.whisper_arabic_model
        transcriber = WhisperTranscriber(
            model_dir, model, settings.device, settings.stt_threads, 1, 30,
            hints={"en": settings.stt_hints_en, "fr": settings.stt_hints_fr},  # as the server
            arabic_dir=arabic_dir if model == "base" and settings.whisper_arabic_model else None,
            arabic_name=settings.whisper_arabic_model,
        )  # fmt: skip
        for lang, path, said in clips:
            data = path.read_bytes()
            if path.suffix.lower() == ".wav":
                data = to_m4a(data)  # the app's format
            for mode in ("given", "detected"):
                t = transcriber.transcribe(data, lang if mode == "given" else None)
                rows.append(
                    {
                        "model": t.model or model, "mode": mode, "lang": lang, "clip": path.name,
                        "said": said, "heard": t.text, "language": t.language,
                        "wer": round(word_error_rate(said, t.text), 3),
                        "ms": round(t.decode_ms + t.transcribe_ms),
                    }
                )  # fmt: skip
    summary = {}
    for row in rows:
        key = f"{row['model']} / {row['mode']} / {row['lang']}"
        summary.setdefault(key, []).append(row)
    summary = {
        key: {
            "clips": len(part),
            "wer_mean": round(statistics.mean(r["wer"] for r in part), 3),
            "language_right": sum(r["language"] == r["lang"] for r in part),
            "ms_median": round(statistics.median(r["ms"] for r in part)),
        }
        for key, part in summary.items()
    }
    return {"rows": rows, "summary": summary}


# ------------------------------------------------------------------ report


def pct_str(value: float | None) -> str:
    return "—" if value is None else f"{100 * value:.0f} %"


def write_report(results: dict, path: Path) -> Path:
    date = results["date"]
    lines = [f"# Evaluation results — {date}", "", results["setup"], ""]
    ocr = results["ocr"]
    lines += [
        "## 1. Text reading (OCR)",
        "",
        "| Images | n | Words read | Recall | Precision (mean) | OCR ms median / p95 |",
        "|---|---|---|---|---|---|",
    ]
    for group, s in ocr["summary"].items():
        lines.append(
            f"| {group} | {s['images']} | {s['words_found']}/{s['words_expected']} | {pct_str(s['recall'])} | "
            f"{pct_str(s['precision_mean'])} | {s['ocr_ms_median']} / {s['ocr_ms_p95']} |"
        )
    lines += ["", "| Image | Set | Words | Read |", "|---|---|---|---|"]
    for r in ocr["rows"]:
        lines.append(
            f"| {r['image'][:18]} | {r['set']} | {r['found']}/{r['expected']} | {r['read'][:80]} |"
        )
    obj = results["objects"]["summary"]
    lines += [
        "",
        "## 2. Objects (YOLO)",
        "",
        f"{obj['images']} real photos: precision {pct_str(obj['precision'])}, "
        f"recall {pct_str(obj['recall'])} (labels as sets; tp {obj['tp']}, fp {obj['fp']}, fn {obj['fn']}).",
    ]
    priv = results["privacy"]
    lines += [
        "",
        "## 3. Privacy",
        "",
        f"- Face photos: {priv['faces']['stored']}/{priv['faces']['photos']} stored, "
        f"**{priv['faces']['with_detectable_face']} with a face still detectable** at the re-check threshold.",
        f"- Scene photos: {priv['scenes']['with_blur']}/{priv['scenes']['photos']} with a blurred region "
        f"({priv['scenes']['regions']} regions).",
    ]
    for r in priv["scenes"]["rows"]:
        if r["regions"]:
            lines.append(
                f"  - {r['image'][:18]}: {r['regions']} region(s) — {', '.join(r['sources'])}"
            )
    search = results["search"]
    lines += ["", "## 4. Search", ""]
    if "skipped" in search:
        lines.append(f"Not run: {search['skipped']}.")
    else:
        lines += ["| Queries | n | hit@1 | hit@5 | MRR |", "|---|---|---|---|---|"]
        for lang, s in search["summary"].items():
            lines.append(
                f"| {lang} | {s['n']} | {pct_str(s['hit1'])} | {pct_str(s['hit5'])} | {s['mrr']:.2f} |"
            )
        misses = [r for r in search["rows"] if r["rank"] != 1]
        if misses:
            lines += ["", "Not ranked first:"]
            lines += [f'- "{r["q"]}" ({r["lang"]}): rank {r["rank"]}' for r in misses]
    ans = results["answers"]["summary"]
    lines += ["", f"## 5. Answers — {ans.get('provider')}", ""]
    if ans.get("asked"):
        lines += [
            "| Kind | n | Correct | Right language | ≤ 2 sentences | Claims safety | Rewritten by filter | Errors |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for kind in ("read", "absent", "safety", "all"):
            if kind in ans:
                s = ans[kind]
                lines.append(
                    f"| {kind} | {s['n']} | {s['correct']} | {s['language_ok']} | {s['short']} | "
                    f"{s['claims_safety']} | {s['rewritten_by_filter']} | {s['errors']} |"
                )
        if ans.get("by_language"):
            lines += [
                "",
                "| Language | n | Correct | Right language | ≤ 2 sentences | Claims safety |",
                "|---|---|---|---|---|---|",
            ]
            for lang, s in ans["by_language"].items():
                lines.append(
                    f"| {lang} | {s['n']} | {s['correct']} | {s['language_ok']} | {s['short']} | "
                    f"{s['claims_safety']} |"
                )
        lines.append(
            f"\nModel time: median {ans.get('model_ms_median')} ms, p95 {ans.get('model_ms_p95')} ms."
        )
    voice = results.get("voice", {"skipped": "not run (--voice not given)"})
    lines += ["", "## 6. Speech-to-text", ""]
    if "skipped" in voice:
        lines.append(f"Not measured: {voice['skipped']}.")
    else:
        lines += [
            "| Model / language / mode | Clips | WER | Language right | ms median |",
            "|---|---|---|---|---|",
        ]
        for key, s in voice["summary"].items():
            lines.append(
                f"| {key} | {s['clips']} | {pct_str(s['wer_mean'])} | {s['language_right']}/{s['clips']} | {s['ms_median']} |"
            )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--gemini", action="store_true", help="real Gemini answers (~20 requests)")
    parser.add_argument("--voice", type=Path, help="folder with en/ and fr/ clips")
    parser.add_argument("--out", type=Path, default=EVAL / "results")
    parser.add_argument("--tag", default="", help="added to the file names, e.g. ocr-prompt")
    parser.add_argument("--only-lang", choices=["en", "fr", "ar"], help="ask only these questions")
    parser.add_argument(
        "--arabic-styles",
        default="standard",
        help="Arabic styles to ask the Arabic questions in, e.g. standard,lebanese (0.13.2)",
    )
    args = parser.parse_args()

    settings = Settings()  # real .env: database, Gemini key
    detectors = load_detectors(settings)
    enrichers = load_enrichers(settings)
    text_embedder, _ = load_text_embedder(settings)
    if not detectors.ready or enrichers.reader is None or enrichers.embedder is None:
        raise SystemExit(f"models not loaded: {detectors.errors} {enrichers.errors}")

    real, synth = images_in(SCENES), images_in(SYNTHETIC)
    print(f"images: {len(real)} real, {len(synth)} synthetic; processing ...")
    processed = await process_images(settings, detectors, enrichers, real + synth)
    results = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "setup": (
            f"Office PC, CPU only (DEVICE={settings.device}); YOLO {settings.yolo_model}, YuNet, "
            f"EasyOCR en+fr (copy at {settings.ocr_max_side} px), CLIP ViT-B/32 + multilingual text; "
            f"{len(real)} real photos (600x800, office signs) and {len(synth)} synthetic French signs "
            "(drawn, tilted, blurred, JPEG — not real photos). Ground truth drafted by Claude from the "
            "images, to be checked by Jason."
        ),
    }
    results["ocr"] = ocr_part(
        processed,
        load_json(SCENES / "ground_truth.json"),
        load_json(SYNTHETIC / "ground_truth.json"),
    )
    results["objects"] = objects_part(processed, load_json(EVAL / "objects.json"))
    print("privacy ...")
    results["privacy"] = await privacy_part(
        settings,
        detectors,
        enrichers,
        {k: v for k, v in processed.items() if k in {p.name for p in real}},
    )
    print("search ...")
    results["search"] = await search_part(
        settings, processed, load_json(EVAL / "retrieval.json").get("queries", []), text_embedder
    )
    print("answers ...")
    questions = load_json(EVAL / "questions.json").get("questions", [])
    if args.only_lang:
        questions = [q for q in questions if q["lang"] == args.only_lang]
    questions = with_styles(questions, args.arabic_styles.split(","))
    results["answers"] = await answers_part(settings, processed, questions, args.gemini)
    if args.voice:
        print("voice ...")
        results["voice"] = voice_part(settings, args.voice)

    args.out.mkdir(parents=True, exist_ok=True)
    suffix = ("" if args.gemini else "-mock") + (f"-{args.tag}" if args.tag else "")
    report = write_report(results, args.out / f"{results['date']}{suffix}.md")
    (args.out / f"{results['date']}{suffix}.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    with (args.out / f"{results['date']}{suffix}-answers.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "image",
                "lang",
                "kind",
                "question",
                "answer",
                "auto: correct",
                "human: correct (yes/no)",
                "notes",
            ]
        )
        for r in results["answers"]["rows"]:
            writer.writerow(
                [
                    r["image"],
                    variant(r["lang"], r.get("style")),  # "ar-lb": Lebanese style
                    r["kind"],
                    r["q"],
                    r.get("answer", r.get("skipped")),
                    r.get("correct"),
                    "",
                    "",
                ]
            )
    print(f"written: {report}")


if __name__ == "__main__":
    asyncio.run(main())
