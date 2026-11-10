# Keyframes, face blur, storage and retention — technical notes

Version 0.3.0 · Week 1, Day 3 · Diagrams: [../diagrams/keyframes.md](../diagrams/keyframes.md)

Scope: choosing useful frames, blurring faces, storing the blurred image with its metadata, and
deleting it when its retention time has passed. No OCR, no object lists, no embeddings, no
questions yet — those modules plug into step 1 of the pipeline later.

## Components

| Where | File | Role |
|---|---|---|
| backend | `app/processing/pipeline.py` | `FramePipeline.ingest`: the **only** code path that writes images to storage |
| backend | `app/processing/quality.py` | blur score, brightness, perceptual hash on a 640 px grey image |
| backend | `app/processing/faces.py` | YuNet face detection, padded boxes, backup head boxes, blur |
| backend | `app/processing/detect.py` | Ultralytics YOLO (here: `person` boxes only), kept offline |
| backend | `app/processing/loader.py` | loads both models once (lifespan), caps threads |
| backend | `app/workers/analysis.py` | bounded analysis queue (thread pool) |
| backend | `app/workers/retention.py` | retention job |
| backend | `app/workers/sampler.py` | `server_only` sampling of the live track |
| backend | `app/api/frames.py` | upload, list, detail, image/thumbnail streaming |
| backend | `app/database/repositories/frames.py`, migration `0002` | `frames`, `pipeline_events` |
| phone | `mobile-pwa/src/filtering/` | Web Worker filter, JPEG, upload |
| dashboard | `dashboard/src/timeline/` | thumbnails of stored frames, live |
| tools | `models/download_models.py`, `backend/scripts/measure_keyframes.py` | weights, measurements |

## Pipeline order (rule 3 — fixed)

1. **Original frame in memory only**: decode the JPEG (uploads) or take the BGR array (server
   sampling); quality check.
2. **Detect and blur**: YuNet faces, YOLO `person` boxes, blur.
3. **Store only the blurred image** and a 320 px thumbnail **made from the blurred image**
   (`FramePipeline._store`, the only caller of `S3Storage.put_bytes`), then the `frames` row with
   `expires_at`.
4. **Discard the original** (it never leaves the worker's memory).

Nothing is stored when: the image cannot be decoded, quality is too low, a detector is not loaded
(`detectors_unavailable`), a detector raises (`face_detection_failed` /
`person_detection_failed`), or anything else fails before step 3 (`pipeline_error`). If the
database write fails after the objects were written, the objects are deleted again.

### Face blur details

| Setting (env) | Default | Meaning |
|---|---|---|
| `FACE_SCORE_THRESHOLD` | `0.4` | YuNet score threshold — low on purpose: a false positive blurs a patch, a miss stores a face |
| `FACE_BOX_PADDING` | `0.25` | each face box grows by 25 % of its size on every side |
| `FACE_BLUR_STRENGTH` | `0.2` | Gaussian sigma = 0.2 × the padded box's long side (kernel scales with the face) |
| `PERSON_CONFIDENCE` | `0.25` | YOLO confidence for `person` |
| `PERSON_HEAD_FRACTION` | `0.30` | backup: top 30 % of a person box with no detected face centre inside |

- YuNet runs on the **full-resolution** frame. Because its anchors do not cover a face that fills
  most of a 1280 px frame, a second pass runs on a copy with a 320 px long side and the boxes are
  merged (this second pass was added during implementation; it costs a few ms).
- The blur is computed on a shrunken copy of the region (sigma ≈ 3 px there) and scaled back —
  the same result as one very large kernel, in about 1 ms.
- No face data is kept: no landmarks, no embeddings, no identities — only the count of blurred
  regions (`frames.faces_blurred`).

## Quality check (phone and server use the same definition)

Greyscale (luma) image with the **long side scaled to 640 px**:

- blur score = variance of the 3×3 Laplacian `[0 1 0; 1 −4 1; 0 1 0]` — keep if `> 100`
- brightness = mean — keep if `40–220` (checked first, reported as `too_dark` / `too_bright`)
- duplicate = 64-bit DCT perceptual hash, Hamming distance to the last kept frame `≥ 10`
- at most one kept frame per 500 ms

The phone reads every threshold from `GET /api/system/config` (`thresholds`, plus
`frame_max_upload_bytes`); nothing is hard-coded in the PWA. The two blur scores are close but not
identical (the browser's canvas scaler is not OpenCV's `INTER_AREA`), so a frame just above the
limit on the phone can be rejected by the server; both values are recorded.

## Strategies

| Strategy | Who picks keyframes | Path |
|---|---|---|
| `hybrid` (default) | phone: Web Worker checks a frame every 250 ms, uploads kept ones | `POST /api/frames` → `ingest` |
| `server_only` | server: `ServerSampler` takes the newest live frame at `SERVER_SAMPLE_FPS` | `ingest(dedupe=True)` |
| `hybrid_ai` | as `hybrid` for now (phone-side YOLO comes later) | `POST /api/frames` → `ingest` |

The phone handles one frame at a time (no backlog on a slow network) and reports its filter
counters with each upload (`phone_filter` event).

## API

| Endpoint | Notes |
|---|---|
| `POST /api/frames` | multipart: `image` (must be `image/jpeg`, JPEG bytes, ≤ 2 MB) + `metadata` JSON (`session_id` of an existing session, `captured_at`, optional phone scores and counters). `200 {stored, reason, frame}` — a rejected frame is a normal answer. `404` unknown session · `413` too large · `415` not a JPEG · `422` bad metadata · `503` analysis queue full (`Retry-After: 1`) |
| `GET /api/frames` | newest first; `session_id`, `from`, `to`, `limit` (≤ 200), `offset`; only `status = active AND expires_at > now` |
| `GET /api/frames/{id}` | detail; `404` when unknown, deleted or expired |
| `GET /api/frames/{id}/image`, `/thumb` | the stored JPEG streamed **through the backend**, `Cache-Control: no-store` |

No presigned S3 URLs are given to browsers: the dashboard is HTTPS and SeaweedFS is plain HTTP
(mixed content), and the storage endpoint stays private.

Events on `WS /ws/events`: `frame.stored`, `frame.rejected` (`reason`), `frames.expired`
(`frame_ids`).

## Database (migration `0002`)

- `frames`: as in CLAUDE.md, plus `source` (`phone`/`server`), `size_bytes`, `faces_blurred`.
  `blur_score`, `brightness`, `phash` are the **server's** measurements.
- `pipeline_events`: `session_id`, `frame_id` (NULL for rejected frames; set to NULL when the
  frame is deleted so the timings survive), `step`, `strategy`, `bytes`, `duration_ms`, `kept`,
  `detail` (jsonb: reason, scores, phone counters), `created_at`.
  Steps: `phone_filter`, `decode`, `quality`, `faces`, `persons`, `blur`, `encode`, `store`,
  `total` (`bytes` of `total` = bytes the phone sent).

## Retention (rule 4)

Every `RETENTION_INTERVAL_S` (60 s): mark expired frames `deleted` → delete image and thumbnail
from SeaweedFS → delete the rows. Idempotent: rows left in `deleted` by an interrupted run are
picked up again, and deleting a missing object is not an error. The API hides a frame as soon as
`expires_at` passes, even before the job runs. Default lifetime: `FRAME_RETENTION_MINUTES=30`.

## Concurrency and configuration

| Setting (env) | Default | Meaning |
|---|---|---|
| `ANALYSIS_WORKERS` | `1` | analysis threads — raise to 2 only if the stream's fps holds |
| `ANALYSIS_QUEUE_SIZE` | `8` | pending frames (running + waiting) before `503` |
| `PROCESSING_THREADS` | `2` | cap for torch and OpenCV threads (applied after Ultralytics is imported, which resets both) |
| `FRAME_MAX_UPLOAD_BYTES` | `2097152` | upload limit |
| `FRAME_JPEG_QUALITY` / `THUMBNAIL_PX` | `85` / `320` | stored image quality, thumbnail long side |
| `MODELS_DIR`, `YUNET_MODEL`, `YOLO_MODEL` | `models/weights`, … | weights from `models/download_models.py` |

The event loop never runs inference: analysis is on the queue's threads, S3 calls go through
`asyncio.to_thread`. If the weights are missing the backend still starts and streams; it only
refuses to store frames (`models_loaded` in `/api/system/status` shows why).

Requirements are split: `requirements.txt` (shared, no torch) is included by
`requirements-cpu.txt` (torch 2.15.0+cpu) and `requirements-gpu.txt` (CUDA build, **not verified
yet**). `opencv-python` is used instead of the headless build because Ultralytics depends on it
and two OpenCV builds in one venv overwrite each other.

## Measurements (this PC, Day 3)

Setup as on Day 2 (8 logical cores, CPU only): `scripts/measure_keyframes.py` publishes FFmpeg
`testsrc2` 1280×720 @ 30 through the real endpoints, one aiortc viewer counts received frames,
backend CPU is `process_cpu_percent` sampled every 3 s. `hybrid`: 2 uploads per second for 60 s,
every 5th blurred and every 8th darkened on purpose. The publisher, the viewer and the uploader
run on the same PC, so they compete with the backend for CPU. **Synthetic pattern, no faces:**
these numbers show the pipeline's cost, not real-world keep rates.

| Run | Viewer fps (target 15) | Backend CPU, % of all cores (median, range) |
|---|---|---|
| Day 2 baseline, 1 viewer | 14.7 | ~4.5 (3.2–6.1) |
| baseline today, 1 viewer, no keyframes (40 s) | 14.8 | 5.0 (3.9–7.6) |
| `hybrid`, 2 uploads/s (60 s) | 14.3 | 11.9 (6.6–20.6) |
| `server_only`, 2 samples/s (60 s) | 14.8 | 18.9 (13.4–22.1) |

Per-step pipeline time, ms (median / p95):

| Step | `hybrid` (121 frames) | `server_only` (136 frames) |
|---|---|---|
| decode | 4.1 / 8.4 | — (frame already in memory) |
| quality | 6.1 / 9.5 | 7.7 / 12.6 |
| faces (YuNet, full res + coarse) | 92.0 / 150.9 | 124.7 / 168.6 |
| persons (YOLO11n) | 67.2 / 132.1 | 89.8 / 143.4 |
| blur | 0.8 / 1.9 | 1.1 / 2.6 |
| encode (image + thumbnail) | 4.4 / 10.9 | 5.7 / 10.5 |
| store (2 objects to SeaweedFS) | 57.0 / 69.2 | 59.4 / 77.5 |
| **total** | **197.0 / 341.0** | **290.8 / 383.0** |

- `hybrid`, 60 s: 121 sent, **85 kept, 36 rejected** (24 blurry, 12 too dark — exactly the frames
  degraded on purpose); 53.4 kB sent per frame on average; stored JPEG 59.9 kB on average
  (57.0–63.5 kB); upload round trip 222 ms median, 405 ms p95; no `503`.
- `server_only`, 60 s: **136 kept, 0 rejected** (the pattern moves constantly, so nothing is a
  duplicate); stored JPEG 56.6 kB on average (38.2–60.4 kB). The total is higher than in `hybrid`
  because the run's `total` also contains the wait for the single worker.
- The stream held its rate with one analysis worker (14.3–14.8 fps against 14.8 without
  keyframes), so `ANALYSIS_WORKERS` stays at 1.

Not measured yet: a real camera, the iPhone's filter time and keep rate, and faces.

## Tests

- `tests/processing/test_faces.py` — blur removes detail at every face size; 25 % padding; backup
  head blur; stored image **and** thumbnail are blurred and the upload itself is never written;
  nothing is written before the blur (call order); a raising face detector, a raising person
  detector, a failing blur and missing detectors all store nothing; no module other than the
  pipeline calls a storage write method.
  **Real photos:** every image in `tests/fixtures/faces/` (git-ignored, consented photos only) is
  processed with the real models and the stored image and thumbnail are re-checked with YuNet at
  threshold 0.3. **These tests skip while the folder is empty.**
- `tests/processing/test_pipeline.py`, `test_sampler.py` — quality, events, dedupe, queue full,
  clean-up after a failed database write, server sampling.
- `tests/api/test_frames.py` — upload validation (404/413/415/422/503), no storage URL in answers.
- `tests/api/test_frames_db.py` — real PostgreSQL + SeaweedFS: upload → list/paging/time range →
  streamed image → expired frames hidden → retention removes objects and rows, idempotent.
- `mobile-pwa/src/filtering/filtering.test.ts`, `dashboard/src/timeline/frames.test.ts`.

## How to verify by hand

1. `backend\.venv\Scripts\python.exe models\download_models.py`, `alembic upgrade head`.
2. Start the backend, both frontends, open the phone app and press Start.
3. Phone: the line "Keyframes: N checked, N sent, N stored" counts up while you move the camera;
   it stops counting "sent" when the camera is still (duplicates) or covered (too dark).
4. Dashboard: thumbnails appear in "Frame timeline" within about a second; point the camera at a
   person — the face is blurred in the thumbnail and in the full image (click it), and the
   thumbnail shows "1 blurred".
5. After 30 minutes (or with `FRAME_RETENTION_MINUTES=1`) the thumbnails disappear and
   `GET /api/frames` no longer lists them.
