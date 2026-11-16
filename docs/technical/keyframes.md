# Keyframes, face blur, storage and retention — technical notes

Version 0.4.0 · Diagrams: [../diagrams/keyframes.md](../diagrams/keyframes.md) ·
Live stream: [streaming.md](streaming.md)

Scope: choosing useful frames from the live stream on the server, blurring faces, storing the
blurred image with its metadata, and deleting it when its retention time has passed. All
processing is on the server; the phone only sends pictures.

## Components

| Where | File | Role |
|---|---|---|
| backend | `app/workers/sampler.py` | takes 1 frame per second from the live stream: the only way frames enter the pipeline |
| backend | `app/processing/pipeline.py` | `FramePipeline.ingest`: the **only** code path that writes images to storage |
| backend | `app/processing/quality.py` | blur score, brightness, perceptual hash on a 640 px grey image |
| backend | `app/processing/faces.py` | YuNet face detection, padded boxes, backup head boxes, blur |
| backend | `app/processing/detect.py` | Ultralytics YOLO, kept offline |
| backend | `app/processing/loader.py` | loads the models once (lifespan), caps threads |
| backend | `app/streaming/live_blur.py` | live privacy filter; its boxes are reused by the pipeline |
| backend | `app/workers/analysis.py` | bounded analysis queue (thread pool) |
| backend | `app/workers/retention.py` | retention job |
| backend | `app/api/frames.py` | list, detail, image/thumbnail streaming (read-only) |
| backend | `app/database/repositories/frames.py`, migration `0002` | `frames`, `pipeline_events` |
| dashboard | `dashboard/src/timeline/` | thumbnails of stored frames, live |
| tools | `models/download_models.py`, `backend/scripts/publish_stills.py` | weights, measurements |

## Pipeline order (rule 3 — fixed)

1. **Original frame in memory only**: the BGR array of the sampled live frame; quality and
   duplicate check.
2. **Detect and blur**: YuNet faces, YOLO `person` boxes, blur. Detection runs on the original
   picture, once: when the live privacy filter (`streaming/live_blur.py`) has already analysed
   this exact picture, its boxes (YuNet at 0.3, same padding and head-area backup) are passed
   in as `FrameInput.detections` and reused (`reuse` step); the sampler takes the newest
   analysed picture unless the filter lags more than 1.5 s. Boxes are used only for the same
   frame object and the same picture size. Without a live result the pipeline runs its own
   `faces` and `persons` steps. A frame is never stored without one or the other.
3. **Re-check**: encode the blurred image, decode those exact JPEG bytes and run YuNet again at
   `FACE_RECHECK_THRESHOLD` (0.3). Anything found is blurred with the same padding, the image is
   re-encoded and checked once more — at most 2 rounds. A face still detected after round 2
   drops the frame (`face_recheck_failed`).
4. **Store only that final image** and a 320 px thumbnail **made from the final image**
   (`FramePipeline._store`, the only caller of `S3Storage.put_bytes`), then the `frames` row with
   `expires_at`.
5. **Discard the original** (it never leaves the worker's memory).

Nothing is stored when: quality is too low or the frame is a near-duplicate, no detection is
available (`detectors_unavailable`), a detector raises (`face_detection_failed` /
`person_detection_failed`), the re-check still finds a face after two rounds or its detector
raises (`face_recheck_failed`), or anything else fails before step 4 (`pipeline_error`). If the
database write fails after the objects were written, the objects are deleted again.

### Face blur details

| Setting (env) | Default | Meaning |
|---|---|---|
| `FACE_SCORE_THRESHOLD` | `0.4` | YuNet threshold for the pipeline's own detection — low on purpose: a false positive blurs a patch, a miss stores a face |
| `FACE_RECHECK_THRESHOLD` | `0.3` | second YuNet instance: the live filter's detection and the re-check on the JPEG about to be stored |
| `FACE_RECHECK_MAX_ROUNDS` | `2` | blur-and-check-again rounds before the frame is dropped |
| `FACE_BOX_PADDING` | `0.25` | each face box grows by 25 % of its size on every side |
| `FACE_BLUR_STRENGTH` | `0.2` | Gaussian sigma = 0.2 × the padded box's long side (kernel scales with the face) |
| `PERSON_CONFIDENCE` | `0.25` | YOLO confidence for `person` |
| `PERSON_HEAD_FRACTION` | `0.30` | backup: top 30 % of a person box with no detected face centre inside |

- YuNet runs on the full-resolution frame, plus a second pass on a copy with a 320 px long side
  (its anchors do not cover a face that fills most of the frame); the boxes are merged.
- The blur is computed on a shrunken copy of the region and scaled back — the same result as
  one very large kernel, in about 1 ms.
- Why the re-check exists: with detection at 0.4 only, 8 of 11 real office photos still had a
  detectable face at 0.3 in the stored image — small faces (9–23 px) in printed photos on a wall
  that scored 0.30–0.42. Some crossed 0.4 only after the blur and JPEG encoding. The re-check
  looks at the decoded bytes that are actually stored, which makes "no detectable face at 0.3"
  true by construction for the stored image.
- No face data is kept: no landmarks, no embeddings, no identities — only the count of blurred
  regions (`frames.faces_blurred`).

## Quality check

Greyscale (luma) image with the **long side scaled to 640 px**:

- brightness = mean — keep if `40–220` (checked first, reported as `too_dark` / `too_bright`)
- blur score = variance of the 3×3 Laplacian `[0 1 0; 1 −4 1; 0 1 0]` — keep if `> 100`
- duplicate = 64-bit DCT perceptual hash, Hamming distance to the last stored frame `≥ 10`

The server samples the live stream once per second (`SERVER_SAMPLE_FPS=1`).

## API

| Endpoint | Notes |
|---|---|
| `GET /api/frames` | newest first; `session_id`, `from`, `to`, `limit` (≤ 200), `offset`; only `status = active AND expires_at > now` |
| `GET /api/frames/{id}` | detail; `404` when unknown, deleted or expired |
| `GET /api/frames/{id}/image`, `/thumb` | the stored JPEG streamed **through the backend**, `Cache-Control: no-store` |

There is no upload endpoint. No presigned S3 URLs are given to browsers: the dashboard is HTTPS
and SeaweedFS is plain HTTP (mixed content), and the storage endpoint stays private.

Events on `WS /ws/events`: `frame.stored`, `frame.rejected` (`reason`), `frames.expired`
(`frame_ids`).

## Database (migration `0002`)

- `frames`: as in CLAUDE.md. `blur_score`, `brightness`, `phash` are the server's measurements.
  `source` is always `server`.
- `pipeline_events`: `session_id`, `frame_id` (NULL for rejected frames; set to NULL when the
  frame is deleted so the timings survive), `step`, `strategy` (always `server_only`), `bytes`,
  `duration_ms`, `kept`, `detail` (jsonb: reason, scores, counts), `created_at`.
  Steps: `quality`, `faces` + `persons` (own detection) or `reuse` (boxes from the live filter;
  `detail`: `faces`, `persons`), `blur`, `encode`, `recheck` (`detail`: `rounds`,
  `regions_added`, and `remaining` when the frame is dropped), `store`, `total`.

## Retention (rule 4)

Every `RETENTION_INTERVAL_S` (60 s): mark expired frames `deleted` → delete image and thumbnail
from SeaweedFS → delete the rows. Idempotent: rows left in `deleted` by an interrupted run are
picked up again, and deleting a missing object is not an error. The API hides a frame as soon as
`expires_at` passes, even before the job runs. Default lifetime: `FRAME_RETENTION_MINUTES=30`.

## Concurrency and configuration

| Setting (env) | Default | Meaning |
|---|---|---|
| `SERVER_SAMPLE_FPS` | `1` | frames per second taken from the live stream |
| `ANALYSIS_WORKERS` | `1` | analysis threads |
| `ANALYSIS_QUEUE_SIZE` | `8` | pending frames (running + waiting); beyond it a sample is skipped |
| `PROCESSING_THREADS` | `2` | cap for torch and OpenCV threads (applied after Ultralytics is imported, which resets both) |
| `FRAME_JPEG_QUALITY` / `THUMBNAIL_PX` | `85` / `320` | stored image quality, thumbnail long side |
| `MODELS_DIR`, `YUNET_MODEL`, `YOLO_MODEL` | `models/weights`, … | weights from `models/download_models.py` |

The event loop never runs inference: analysis is on the queue's thread, the live blur on its own
thread, S3 calls go through `asyncio.to_thread`. If the weights are missing the backend still
starts; it stores nothing and withholds the live view (`models_loaded` in `/api/system/status`).

Requirements are split: `requirements.txt` (shared, no torch) is included by
`requirements-cpu.txt` (torch 2.15.0+cpu) and `requirements-gpu.txt` (CUDA build, **not verified
yet**). `opencv-python` is used instead of the headless build because Ultralytics depends on it
and two OpenCV builds in one venv overwrite each other.

## Measurements (this PC: 8 logical cores, CPU only)

All runs: `scripts/publish_stills.py` plays the phone on the same PC — it sends the 11 consented
face photos (1280×720) at 2 per second for 60 s through `WS /ws/publish`, with one WebRTC
viewer. Live blur and storage pipeline both running. This shows the server's cost; it says
nothing about what the iPhone's camera delivers (see streaming.md for the phone's numbers).

| Measure | Pipeline detects by itself | Pipeline reuses the live detection |
|---|---|---|
| Backend CPU, % of all cores (median) | 32.9 | 12.3 |
| Live blur, ms (median / p95) | 387 / 559 | 124 / 229 |
| Capture → blurred picture ready, ms (median / p95) | 419 / 612 | 134 / 239 |
| Sent → decoded by the viewer, ms (median / p95) | 422 / 469 | 156 / 234 |
| Pipeline worker busy, ms per second | 563 | 74 |
| Stored / rejected as duplicate | 31 / 24 | 28 / 33 |

Per step with reuse (median / p95, ms): quality 4.3 / 7.3 · reuse 0 · blur 1.9 / 4.3 ·
encode 5.0 / 7.3 · recheck 142.8 / 230.7 · store 20.3 / 66.6. 28 frames stored, 28 re-checked.

Re-check on the 11 photos (pipeline alone, in-memory storage, 3 runs each): stored image and
thumbnail clean at 0.3 for 11 / 11 (3 / 11 before the re-check existed); 3 photos needed no
extra round, 6 one round, 2 two rounds; no frame dropped. Each check runs both YuNet passes;
the 320 px pass costs about 30 ms and is kept because it is the one that finds a face filling
most of the frame.

## Tests

- `tests/processing/test_faces.py` — blur removes detail at every face size; padding; backup
  head blur; stored image **and** thumbnail are blurred and the input itself is never written;
  nothing is written before the blur; a raising detector, a failing blur and missing detectors
  store nothing; the re-check (one round, two rounds, drop after round two, raising detector,
  it sees the stored bytes); no module other than the pipeline calls a storage write method.
  **Real photos** in `tests/fixtures/faces/` (git-ignored, consented): stored image and
  thumbnail are re-checked with YuNet at 0.3; small copies of the photo's own face (10, 16 and
  24 px) pasted into the background must not be detectable either. Skipped while the folder is
  empty.
- `tests/processing/test_reuse.py` — reused boxes replace the pipeline's detection only for the
  same picture; fallback to own detection; never stored without one or the other; real photos
  pass the re-check with reused boxes.
- `tests/processing/test_pipeline.py`, `test_sampler.py` — quality, events, dedupe, queue full,
  clean-up after a failed database write, sampling.
- `tests/api/test_frames_db.py` — real PostgreSQL + SeaweedFS: store → list / paging / time
  range → streamed image → expired frames hidden → retention removes objects and rows.
- `dashboard/src/timeline/frames.test.ts`.

## How to verify by hand

1. `backend\.venv\Scripts\python.exe models\download_models.py`, `alembic upgrade head`.
2. Start the backend and the dashboard, then the app on the phone (`mobile/README.md`) or
   `python -m scripts.publish_stills --images tests/fixtures/faces` to play the phone.
3. Dashboard: thumbnails appear in "Frame timeline" about once per second while the scene
   changes; a face is blurred in the live view, in the thumbnail and in the full image.
4. After 30 minutes (or with `FRAME_RETENTION_MINUTES=1`) the thumbnails disappear and
   `GET /api/frames` no longer lists them.
