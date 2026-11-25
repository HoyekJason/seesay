# Keyframes, face blur, storage and retention — technical notes

Version 0.5.0 · Diagrams: [../diagrams/keyframes.md](../diagrams/keyframes.md) ·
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

Since 0.5.0 two things happen between steps 2 and 3 — the object list and enhancement — and a
second stage follows storage. They are described in "Enhancement, objects and enrichment" below.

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
| `PERSON_HEAD_SKIP_HAND_AT_EDGE` | `true` | no backup for a person box that touches a side edge AND the bottom edge with its top low in the frame |
| `PERSON_HEAD_EDGE_MARGIN` | `0.02` | within 2 % of the width / height counts as touching an edge |
| `PERSON_HEAD_SKIP_TOP_BELOW` | `0.40` | ... and the box's top is below 40 % of the height (the lower 60 %) |

- **Hand at the frame's edge (Nov 20):** holding a product up to the phone, 15 of 16 blurred
  regions came from the head-area backup on the hand, which YOLO reports as a `person`
  (confidence 0.31–0.85) entering from a side edge and reaching the bottom; the "head" was the
  product. All 15 boxes touch a side edge, 14 also the bottom, with the top at 46–91 % of the
  height; the 13 person boxes in the 11 consented office photos touch the bottom only. The
  backup is therefore skipped for a box at a side edge AND the bottom edge with its top below
  40 % of the height (1 of the 15 hand boxes still blurred, 0 of the 13 real person boxes
  affected). Faces are blurred regardless, the re-check still runs, and the live filter uses
  the same rule. Tested with photos in `tests/fixtures/faces/backup/{behind,side,seated,hand}/`.
- **Region sources:** the `blur` event lists every region (`face` with its YuNet score, or
  `person_head` with the person box's YOLO confidence and box) and the person boxes skipped as
  `hand_at_edge`; the `recheck` event lists what it added (round, score, box).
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

## Enhancement, objects and enrichment (0.5.0)

| Where | File | Role |
|---|---|---|
| backend | `app/processing/enhance.py` | CLAHE and unsharp mask |
| backend | `app/processing/ocr.py` | EasyOCR reader (en, fr) |
| backend | `app/retrieval/embeddings.py` | CLIP ViT-B/32 image embedding from a stored JPEG |
| backend | `app/workers/enrichment.py` | stage 2 queue and worker |
| backend | migration `0003` | `detected_objects`, `ocr_results`, `frame_embeddings`, `frames.informative` |
| dashboard | `src/timeline/FrameDetailPanel.tsx` | text and objects of a clicked frame |
| tools | `scripts/enrich_report.py` | scene photos: text read against a ground-truth file |

**Stage 1 additions** (still inside `FramePipeline`, before the blur):

- **Objects.** The single YOLO inference (the live filter's, or the pipeline's own when there is
  no live result) returns every class. Persons are stored at the detector's threshold, other
  classes from `OBJECT_STORE_CONFIDENCE` (0.4). They are written with the frame row.
- **Enhancement.** Brightness 20–40 → CLAHE on the lightness channel; blur score 60–100 → a
  light unsharp mask (sigma 1.5 px, amount 0.7). Below 20 or below 60 the frame is rejected.
  A dark frame's blur score is low only because it is dark, so its sharpness is judged after
  CLAHE: below 60 then → rejected as `blurry`; 60–100 → sharpened as well. Enhancement does not
  move pixels, so the boxes found on the original stay valid. The stored image is the enhanced
  and blurred one; `frames.blur_score` / `brightness` keep the values before, and the `enhance`
  step records before and after.

**Stage 2 — enrichment** (own worker thread, after the frame is stored):

1. OCR on the enhanced unblurred picture. It exists only in the enrichment queue, in memory,
   and is released as soon as OCR finishes or the job is skipped. Lines with confidence ≥ 0.4
   are stored (text, confidence, box, language). EasyOCR's Latin model reads English and French
   without saying which: `language` is `fr` only when French-only characters appear.
   - **Smaller copy (0.5.1):** OCR reads a copy whose long side is `OCR_MAX_SIDE` (960 px);
     the boxes are scaled back to the stored image's pixels (`ocr.read_downscaled`). The copy
     lives only for that call.
   - **Only when the scene changed (0.5.1):** decided when the frame **enters** the queue, by
     comparing it with the last frame of the same session that was sent to OCR. OCR runs when
     the perceptual-hash distance is >= `OCR_SCENE_MIN_HAMMING` (16), or the set of object
     labels is different, or `OCR_MAX_INTERVAL_S` (10 s) passed. Otherwise the picture is
     released at once, `ocr_skipped_unchanged` is recorded (detail: distance, age) and only
     the embedding waits in the queue. If that reference frame is then dropped from the queue
     or its OCR fails, the reference is cleared and the next frame is read. A frame skipped as
     unchanged is stored without text of its own (nothing is copied from the reference frame,
     rule 5), so its `informative` comes from its objects only.
2. Embedding (512-dim, normalised) from the stored blurred JPEG — the exact bytes written.
3. `frames.informative` = text or at least one object; event `frame.enriched`.

- **Queue:** `ENRICHMENT_QUEUE_SIZE` (4) waiting frames. When full, the oldest waiting frame is
  dropped, its picture released, and `enrichment_skipped` recorded; the frame stays stored.
- **Failures:** an OCR or embedding error, or a model that is not loaded, leaves the frame
  stored without that data and records the failed step. Only face-detection failures drop a frame.
- **Privacy:** no image bytes and no embedding derived from the unblurred picture are written.
  OCR text and object labels from it are.
- **DEVICE:** EasyOCR (`gpu=`) and CLIP (`device=`) follow `DEVICE`; no code change on a GPU.
- **Threads:** OCR keeps the `PROCESSING_THREADS` cap (2) for torch and OpenCV, so the live
  blur is not starved; 0.5.1 does not change it.
- Events: `ocr` (detail: texts, reason — `first`, `scene_changed`, `objects_changed`,
  `interval`), `ocr_skipped_unchanged`, `embedding`, `enriched` (duration = frame stored →
  frame enriched) and `enrichment_skipped` (detail: `queue_full` and the OCR decision that had
  been made for that frame) in `pipeline_events`.

## Quality check

Greyscale (luma) image with the **long side scaled to 640 px**:

- brightness = mean — keep if `40–220`; `20–40` is enhanced; below 20 `too_dark`, above 220
  `too_bright` (checked first)
- blur score = variance of the 3×3 Laplacian `[0 1 0; 1 −4 1; 0 1 0]` — keep if `> 100`;
  `60–100` is sharpened; below 60 `blurry`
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

## Database (migrations `0002`, `0003`)

- `detected_objects`, `ocr_results` (GIN trigram index on `text`), `frame_embeddings`
  (`vector(512)`, HNSW cosine index) and `frames.informative` come with `0003`. All three tables
  reference the frame with `ON DELETE CASCADE`, so retention removes them with it.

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

### With enrichment (0.5.0, Nov 17)

Same 60-second run (11 office photos, 1280×720, 2 per second), all four models loaded:

| Measure | Result |
|---|---|
| Backend CPU, % of all cores (median) | 41.9 (was 12.3 without enrichment) |
| Live blur, ms (median / p95) | 235 / 337 (was 124 / 229: it now shares the CPU with OCR) |
| Capture → blurred picture ready, ms (median / p95) | 260 / 380 |
| Pipeline worker busy | 131 ms per second (13 %) |
| Enrichment worker busy | more than 100 %: it never caught up during the run |
| Stored frames / enriched / skipped | 28 / 10 / 17 (61 % skipped; 1 still in progress at the end) |
| Frame stored → frame enriched, s (median / p95) | 16.4 / 25.0 |

Per step (median / p95, ms): quality 6.5 / 13.2 · reuse 0 · blur 2.1 / 6.6 · encode 7.5 / 11.4 ·
recheck 172 / 563 · store 56 / 68 · **ocr 8370 / 8841** · embedding 194 / 261.

OCR alone, one photo, nothing else running (2 threads unless noted):

| Picture long side | OCR time | Text read |
|---|---|---|
| 1280 px | 7.5 s | el, oftware, lakes, like, Spolsky, time" |
| 1280 px, 4 threads | 5.2 s | same |
| 960 px | 5.0 s | el, oftware,', akes, like, Spolsky, time" |
| 640 px | 2.5 s | akes, ,like, Spolsky, time |

The text in those photos is a wall quote partly outside the frame and seen at an angle from
about four metres; nothing was written down as ground truth for them.
`tests/fixtures/scenes/` is still empty, so text read against listed text is **not measured**.

**The enrichment worker is over 70 % busy.** Options listed on Nov 17: the GPU laptop,
OCR on a smaller copy, sampling every 2 s, more OCR threads, OCR only when the scene changed.
The smaller copy and the scene rule were built in 0.5.1 (below).

### OCR load reduced (0.5.1, Nov 17)

Built: OCR on a 960 px copy, and OCR only when the scene changed (see stage 2 above). Thread cap
unchanged (2). Both runs of each pair were made the same afternoon, one after the other. The
PC was busier than in the morning run above (60–80 % CPU used by other programs before the
backend started), so OCR at full size took 15 s instead of 8 s: compare within a table, not
with the morning numbers. "Before" is 0.5.0 behaviour (for the slow pan: 0.5.1 started with
`OCR_MAX_SIDE=0 OCR_SCENE_MIN_HAMMING=0`, which reads every frame at full size).

**A — the 11 office photos in a loop** (same input as the runs above). Storage already drops
the repeats, and what is left alternates between four different scenes every second — the
worst case for the scene rule: every stored frame really is a new scene.

| Measure | Before (0.5.0) | After (0.5.1) |
|---|---|---|
| Backend CPU, % of all cores (median) | 52.7 | 49.1 |
| Live blur, ms (median / p95) | 426 / 615 | 437 / 1209 |
| Pipeline worker busy, ms per second | 318 | 377 |
| Enrichment worker busy | 178 % | 143 % |
| OCR per frame, ms (median / p95) | 15 200 / 15 450 | 8 635 / 11 888 |
| Stored / enriched | 29 / 7 | 26 / 9 |
| OCR read / skipped as unchanged / skipped, queue full | 7 / 0 / 21 (72 %) | 9 / 0 / 16 (62 %) |
| Frame stored → frame enriched, s (median / p95) | 24.2 / 46.7 | 16.9 / 27.2 |

**B — slow pan:** each of the 11 photos becomes 10 pictures panning across it (80 % crop, 5 s
per scene at 2 pictures per second), like walking past a wall. Made from the face fixtures in a
temporary folder, not kept.

| Measure | Before (0.5.0 behaviour) | After (0.5.1) |
|---|---|---|
| Backend CPU, % of all cores (median) | 52.3 | 52.5 |
| Live blur, ms (median / p95) | 445 / 614 | 457 / 893 |
| Pipeline worker busy, ms per second | 369 | 414 |
| Enrichment worker busy | 184 % | 133 % |
| OCR per frame, ms (median / p95) | 15 404 / 16 231 | 9 105 / 11 694 |
| Stored / enriched | 53 / 7 | 51 / 11 |
| OCR read / skipped as unchanged / skipped, queue full | 7 / 0 / 45 (85 %) | 8 / 3 / 40 (78 %) |
| Frame stored → frame enriched, s (median / p95) | 19.4 / 49.5 | 13.6 / 21.8 |

Of the 40 frames dropped in B-after, the scene rule had chosen to read 31 (21 scene changed,
10 objects changed) and 9 were unchanged frames waiting only for their embedding.

"Enrichment worker busy" divides all OCR + embedding time by the 60 s of sending; the worker
keeps going while the script waits for the queue to empty, so it can exceed 100 %.

**What this shows:**

- The 960 px copy makes OCR about 1.7× faster under the same load (15.4 s → 9.1 s).
- The scene rule works as written, but in a moving scene most stored frames are new scenes:
  a pan moves the hash by 2–12 per half second, so the distance to the last read frame reaches
  16 within about two stored frames, and YOLO's label set changes often
  (`person, tv` / `person` / `chair, person, potted plant, tv`). Even the slow pan asks for
  about 31 OCR runs a minute; this CPU does about 6.
- Live blur did not get better: it follows the whole CPU's load, and the enrichment worker is
  still busy all the time. Its p95 went up in both "after" runs (A had one 0.7 s stall); with
  one run each this is within this PC's run-to-run noise — not shown either way.
- **On this CPU the enrichment queue still drops most frames.** Remaining options:
  1. **Run OCR on the GPU laptop** (`DEVICE=cuda`) — see `gpu-laptop.md`; not measured yet.
  2. Sample every 2 s (halves the stored frames).
  3. Ignore object labels in the scene rule, or only compare some classes, and raise
     `OCR_SCENE_MIN_HAMMING` — threshold choices to tune with eval data.
  4. Give unchanged frames (embedding only, ~0.3 s) their own slot so they are not dropped
     behind an OCR job.

## Tests

- `tests/processing/test_enhance.py` — the bands; CLAHE and unsharp mask; pixels do not move;
  enhanced frames are stored blurred with before/after scores; frames below the bands are
  rejected; objects from one inference, stored by threshold, also from a reused live result.
- `tests/processing/test_enrichment.py` — text + embedding + `informative`; the unblurred
  picture is released after OCR; OCR / embedding failures and missing models keep the frame;
  the full queue drops the oldest and records it; OCR on a 960 px copy with boxes scaled back;
  OCR only when the scene changed (hash distance, labels, interval, per session; decided on
  entry, unchanged pictures released at once; a dropped or failed reference is forgotten); the
  privacy rule (no image bytes and no
  embedding from the unblurred picture are written; the embedding input is the stored file).
- `tests/processing/test_models_real.py` — EasyOCR reads printed English and French; CLIP gives
  a normalised 512-dim vector; both honour `DEVICE`; scene photos against `ground_truth.json`
  (skipped while `tests/fixtures/scenes/` is empty).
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
