# CLAUDE.md — An AI That Describes the World Out Loud

Course project: Multimedia Database and Image Processing (Université Antonine, Fall 2026–2027).
Solo developer: Jason. Deadline: Dec 2, 2026 (feature freeze Fri Nov 27).

A voice assistant with eyes for blind and visually impaired users. An iPhone streams its rear
camera live to a local server. The server keeps useful frames, reads text (OCR), detects objects,
and stores everything in a multimedia database. The user asks a question by voice and hears a
short, honest answer grounded only in what the camera saw — including things seen earlier
("What was written on the door I just passed?"). A web dashboard shows the live stream, the
frame timeline, and the question/answer history.

---

## Non-negotiable rules (graded — never break these)

1. **Never say something is "safe".** The assistant is a helper, not a replacement for a cane or
   guide dog. Every answer passes through `assistant/safety.py`, which rejects or rewrites answers
   containing "safe", "safely", "sûr", "sans danger", "en sécurité", "آمن" (and variants).
   Prompt instructions alone are not enough — the post-filter is mandatory.
2. **Admit uncertainty.** When evidence is weak (no relevant frame, low OCR confidence, blurry
   frame, model unsure), answer "I'm not sure" / "Je ne suis pas sûr" plus what *is* known.
   Note: "sûr" in "pas sûr" is allowed — the safety filter must whitelist uncertainty phrases.
3. **No face recognition, ever — and no unblurred face is ever stored.** Detecting that a person
   is present is fine. Identifying who they are is not. Ingestion order in
   `processing/pipeline.py` is fixed; everything before step 6 happens **in memory** only:
   1. quality check on the original frame;
   2. on the ORIGINAL picture: find faces with OpenCV YuNet (`cv2.FaceDetectorYN`) and persons
      with the server's own YOLO — once per picture. The live privacy filter already does this
      for every live picture (YuNet at the 0.3 re-check threshold); the pipeline reuses those
      boxes only when they come from the exact same picture (same frame object, same size).
      If there is no live result for that picture, the pipeline runs its own detection. A frame
      is never stored without one or the other;
   3. enhancement when the frame is in the recoverable band (CLAHE for dark frames, light
      sharpening for slightly blurry ones — see thresholds). Enhancement does not move pixels,
      so the boxes from step 2 stay valid. Then, on the enhanced image: OCR, objects, CLIP
      embedding;
   4. blur the faces (boxes padded); as a backup, blur the head area (top ~30%) of every YOLO
      `person` box that has no detected face inside;
   5. re-check on the FINAL image: encode the blurred image, decode those exact JPEG bytes and
      run YuNet again at the re-check threshold; blur anything found (same padding), re-encode
      and check once more — at most 2 rounds. A face still detected after round 2 drops the
      frame (`face_recheck_failed`). This step always runs, whichever way step 2 got its boxes;
   6. write ONLY that final image and a thumbnail made from it to SeaweedFS;
   7. discard the original and the enhanced copy. If face or person detection raises or is not
      available, drop the frame — never store it unblurred.

   The server ALWAYS runs its own person detection before storing a frame, in every strategy
   (`server_only`, `hybrid`, `hybrid_ai`). Objects sent by the phone never replace it.
   `FramePipeline.ingest` is the only code path that writes images to storage; phone uploads
   and server-side sampling both go through it.
   **Live pictures are blurred too.** Every live picture is face-blurred on the server
   (`streaming/live_blur.py`: YuNet at the re-check threshold, same padding, backup head blur;
   no re-check round) before it is sent to a dashboard viewer. If it cannot be blurred
   (detection failed, models not loaded) it is withheld, a `privacy.unavailable` event is
   published and the dashboard shows "privacy filter unavailable" — never the unblurred picture.
   **Any frame sent to a vision model (Gemini, Ollama) is the blurred one**
   (`StreamManager.latest_blurred_frame()` for live frames; stored frames are already blurred).
   The unblurred original may be used only by local processing on the server (quality, OCR,
   objects, embedding) and never leaves it. `tests/streaming/test_live_privacy.py` enforces
   this, including that no module outside local processing reads the original live frame.
   The live video is displayed on the dashboard but never recorded.
   Tests in `tests/processing/test_faces.py` must assert that no stored image contains a
   detectable face.
4. **Keep only what is needed.** Every frame has `expires_at`. The retention job deletes the
   object from SeaweedFS AND the database rows. Default retention: 30 minutes (configurable).
5. **Answer only from evidence.** Never invent text, objects, or layout. If the most recent
   relevant frame is old, say how old instead of pretending it is live.
6. **Short spoken answers.** 1–2 sentences, in the language of the question.
7. **No secrets in git.** `.env`, certificates, API keys, and model weights are git-ignored.

---

## Architecture

```
iPhone (React PWA, Safari, iOS 26+)
 ├─ WebRTC video track ───────────► backend/streaming (aiortc) ──MediaRelay──► dashboard (WebRTC)
 ├─ Web Worker: blur / brightness / perceptual-hash filter, resize, JPEG
 ├─ ONNX Runtime Web (WebGPU, WASM fallback): YOLO nano
 ├─ selected keyframe + metadata ─► POST /api/frames
 └─ voice question (audio/mp4) ───► POST /api/questions ──► spoken answer (Web Speech API)

backend (FastAPI)
 processing/  OpenCV quality checks, CLAHE enhancement, YOLO, EasyOCR, face blur
 retrieval/   multilingual CLIP embeddings, time / text (pg_trgm) / vector (pgvector) search
 assistant/   faster-whisper → intent routing → retrieval → VisionLLM → safety filter
 storage/     S3 client (boto3) → SeaweedFS
 database/    SQLAlchemy 2 async + Alembic → PostgreSQL + pgvector

Images live in SeaweedFS (S3-compatible). PostgreSQL stores only object keys + metadata.
```

**Key design rule:** the live-stream path and the AI path are independent. The dashboard must keep
showing video while a model is busy. Never run heavy inference on the asyncio event loop — use a
worker queue / thread or process pool.

### Processing strategies (for the required performance comparison)

Selected by `STRATEGY` env var; the phone reads it from `GET /api/system/config`.

| Value | Phone does | Server does |
|---|---|---|
| `server_only` | streams only | grabs frames from the WebRTC track at `SERVER_SAMPLE_FPS`, filters, analyzes |
| `hybrid` (default) | quality filter + upload keyframes | validates quality, analyzes |
| `hybrid_ai` | quality filter + YOLO + upload keyframes with objects | validates, runs its own person detection (never skipped), OCR, CLIP; may reuse the phone's objects for the database |

Every keyframe and pipeline step writes to `pipeline_events` so strategies can be compared
(frames sent, bytes sent, frames kept, per-step latency).

**Informative frame:** a stored frame with OCR text or at least one detected object. Stored as
the boolean `frames.informative`.

### Question routing

`assistant/router.py` classifies each transcribed question:
- **now** — "what's in front of me", "qu'est-ce qu'il y a devant moi" → use the latest live frame
  (grab from the WebRTC track, or newest keyframe if < 2 s old).
- **past** — "earlier", "before", "I passed", "previous", "tout à l'heure", "avant", "précédent",
  "que j'ai passé" → retrieval over stored frames (time + OCR text + CLIP), top-k frames.
- Ambiguous → keyword rules first, then a cheap LLM classification call as fallback.

### VisionLLM providers

`assistant/llm/base.py` defines `VisionLLM.answer(question, language, frames, context) -> Answer`.
Implementations: `GeminiProvider` (google-genai SDK), `OllamaProvider` (Qwen3-VL), `MockProvider`
(deterministic, for tests). Chosen by `VISION_PROVIDER`. On Gemini error/timeout, fall back to
Ollama if available, else return an honest "I can't answer right now".
Gemini free tier: prompts may be used by Google — send only selected frames; stored frames are
already face-blurred, live frames are blurred just before the call.

---

## Repository layout

```
multimedia-ai/
├── CLAUDE.md
├── README.md
├── CHANGELOG.md
├── .env.example
├── mobile-pwa/            React + Vite + TypeScript PWA (iPhone)
│   └── src/{api,camera,streaming,filtering,detection,voice,ui}/
├── dashboard/             React + Vite + TypeScript
│   └── src/{api,live,timeline,search,history,status}/
├── backend/
│   ├── requirements.txt   shared, no torch — install requirements-cpu.txt or requirements-gpu.txt
│   ├── app/
│   │   ├── main.py        FastAPI app, lifespan loads models once
│   │   ├── core/          config (pydantic-settings), logging, events bus
│   │   ├── api/           routers: sessions, stream, events, frames, system (+ questions)
│   │   ├── streaming/     manager.py (peer connections, MediaRelay), tracks.py, grabber.py
│   │   ├── processing/    quality.py, faces.py, detect.py, loader.py, pipeline.py
│   │   │                  (+ enhance.py, ocr.py)
│   │   ├── retrieval/     (embeddings.py, search.py)
│   │   ├── assistant/     (stt.py, router.py, prompts.py, safety.py, llm/{base,gemini,ollama,mock}.py)
│   │   ├── storage/       s3.py
│   │   ├── database/      models.py, session.py, repositories/{sessions,frames}.py
│   │   └── workers/       analysis.py (queue), retention.py, sampler.py (server_only)
│   ├── alembic/           versions/0001_initial.py, 0002_frames.py
│   ├── scripts/           measure_keyframes.py (stream + keyframe load, per-step timings)
│   └── tests/             api/, processing/, streaming/; fixtures/faces/ is git-ignored
│                          (consented photos only)
├── models/                download_models.py; weights/ (git-ignored)
├── eval/                  (labeled signs, objects, retrieval queries, answer-accuracy sheet)
├── infrastructure/        docker-compose.yml, seaweedfs config, certs/ (git-ignored)
├── docs/                  technical/ and diagrams/ (same base name per module)
└── notes/                 session summaries
```

Names in parentheses are planned and do not exist yet (as of version 0.3.0).

---

## Stack and versions

Installed and in use (version 0.3.0; exact pins in `backend/requirements*.txt` and the
`package.json` files):

- Python 3.11, FastAPI, Uvicorn (HTTPS), Pydantic v2, pydantic-settings
- SQLAlchemy 2 async + asyncpg, Alembic, pgvector, pg_trgm
- aiortc 1.16 + av 18.1 (PyAV) for WebRTC (later also audio decoding)
- OpenCV 5.0 (`opencv-python`, not the headless build: Ultralytics depends on it), numpy
- torch 2.15 CPU + torchvision (`requirements-cpu.txt`; `requirements-gpu.txt` holds the CUDA
  build and is not verified yet), Ultralytics YOLO (`yolo11n.pt`, configurable), kept offline
- OpenCV YuNet (`face_detection_yunet_2023mar.onnx`) for face detection
- boto3 against the SeaweedFS S3 endpoint
- Frontends: React 19, Vite 8, TypeScript 6 strict, vite-plugin-pwa, Vitest
- Docker Compose: `pgvector/pgvector:0.8.7-pg17`, `chrislusf/seaweedfs:4.51`

Planned, not installed yet:

- EasyOCR (en, fr; ar optional)
- sentence-transformers: `clip-ViT-B-32` (images) + `clip-ViT-B-32-multilingual-v1` (text) → 512-dim
- faster-whisper (`small` on CPU dev, larger on GPU laptop)
- google-genai (Gemini), Ollama (Qwen3-VL) via HTTP
- onnxruntime-web (phone-side YOLO)

Gemini model name is NOT hard-coded — read `GEMINI_MODEL` from env (pick a free-tier Flash model
in Google AI Studio).

---

## Environment (.env)

```
DATABASE_URL=postgresql+asyncpg://mmai:mmai@localhost:5432/mmai
S3_ENDPOINT=http://localhost:8333
S3_ACCESS_KEY=...            S3_SECRET_KEY=...
S3_BUCKET=frames
VISION_PROVIDER=mock         # gemini | ollama | mock (mock until a Gemini key is set)
GEMINI_API_KEY=...           GEMINI_MODEL=...
OLLAMA_URL=http://localhost:11434   OLLAMA_MODEL=qwen3-vl
WHISPER_MODEL=small          DEVICE=cpu        # cpu | cuda
YOLO_MODEL=yolo11n.pt        MODELS_DIR=models/weights
STRATEGY=hybrid              SERVER_SAMPLE_FPS=1
THRESHOLDS__KEYFRAME_MIN_INTERVAL_MS=1000      THRESHOLDS__KEYFRAME_MAX_PER_SECOND=1
FRAME_RETENTION_MINUTES=30   RETENTION_INTERVAL_S=60
FACE_SCORE_THRESHOLD=0.4     FACE_BOX_PADDING=0.25     PERSON_HEAD_FRACTION=0.30
FACE_RECHECK_THRESHOLD=0.3   FACE_RECHECK_MAX_ROUNDS=2
FRAME_MAX_UPLOAD_BYTES=2097152
ANALYSIS_WORKERS=1           ANALYSIS_QUEUE_SIZE=8     PROCESSING_THREADS=2
ICE_SERVERS=[]               VIEWER_MAX_WIDTH=640      VIEWER_FPS=15
TLS_CERT=infrastructure/certs/server.pem   TLS_KEY=infrastructure/certs/server-key.pem
```

`.env.example` lists the variables with comments; every one has a default in
`backend/app/core/config.py`.

Ports: backend 8000 (HTTPS), mobile-pwa 5173, dashboard 5174, postgres 5432, seaweedfs S3 8333,
ollama 11434.

---

## Commands (Windows / PowerShell)

```powershell
# infrastructure
docker compose -f infrastructure/docker-compose.yml up -d

# backend
cd backend
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements-cpu.txt        # requirements-gpu.txt on the NVIDIA laptop
python ..\models\download_models.py        # YuNet + YOLO weights (git-ignored)
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000 --ssl-certfile ../infrastructure/certs/server.pem --ssl-keyfile ../infrastructure/certs/server-key.pem
pytest -q
ruff check . ; ruff format .
python -m scripts.measure_keyframes --mode hybrid --seconds 60   # backend must be running

# frontends (each folder)
npm install; npm run dev                   # both Vite configs already set host: true
npm run build; npm run lint; npm test

# certificates (once): mkcert -install; mkcert -cert-file server.pem -key-file server-key.pem <LAN-IP> localhost
# then email rootCA.pem to yourself, open the attachment on the iPhone, install the profile, and
# enable it in Settings → General → About → Certificate Trust Settings.
```

---

## Database (summary — Alembic is the source of truth)

Exist today (migrations `0001`, `0002`):

- `devices`, `sessions` (start/end/status, strategy)
- `frames` (id uuid, session_id, source phone|server, captured_at, received_at, bucket,
  object_key, thumb_key, width, height, size_bytes, blur_score, brightness, phash,
  enhanced bool, faces_blurred, status active|deleted, expires_at)
- `pipeline_events` (session_id, frame_id nullable, step, strategy, bytes, duration_ms,
  kept bool, detail jsonb, created_at) — `frame_id` becomes NULL when the frame is deleted, so
  the timings survive retention

Planned:

- `frames.informative` bool (OCR text or at least one detected object)
- `detected_objects` (frame_id, label, confidence, bbox jsonb, source phone|server)
- `ocr_results` (frame_id, text, confidence, bbox jsonb, language) — GIN trigram index on text
- `frame_embeddings` (frame_id, model, embedding vector(512)) — HNSW cosine index
- `questions` (session_id, text, language, intent now|past, asked_at)
- `answers` (question_id, text, uncertain bool, provider, model, latency jsonb per step)
- `answer_sources` (answer_id, frame_id, rank, score)

Retention: mark `status=deleted` → delete S3 objects → delete rows. Idempotent; safe to re-run.
The API hides a frame as soon as `expires_at` passes, even before the job runs.

## API

```
POST /api/sessions                 start session (returns id, strategy)
POST /api/stream/offer             phone SDP offer → answer (publish)
POST /api/stream/watch             dashboard SDP offer → answer (relayed track)
WS   /ws/events                    status, new frames, questions/answers → dashboard
POST /api/frames                   multipart: image (image/jpeg only, max 2 MB) + metadata JSON
                                   (existing session id, scores, phash, objects)
GET  /api/frames                   list (paged, filters: session, time range; expires_at > now)
GET  /api/frames/{id}              detail (image_url / thumb_url point to the two routes below)
GET  /api/frames/{id}/image        stored (face-blurred) JPEG, streamed through the backend
GET  /api/frames/{id}/thumb        its thumbnail (no presigned S3 URLs are given to browsers)
GET  /api/frames/search            q, lang, from, to, object → ranked frames
POST /api/questions                multipart audio OR JSON text, lang
GET  /api/questions/history
GET  /api/system/status            models loaded, GPU/CPU/RAM, queue depth
GET  /api/system/config            strategy, thresholds for the phone
GET  /api/metrics                  aggregates from pipeline_events
```

---

## Starting thresholds (tune with eval data, keep in config)

- Blur: variance of Laplacian on 640-px grayscale (long side), same definition on phone and
  server. Above 100 → keep. **Recoverable band 60–100** → uploaded and lightly sharpened
  instead of rejected. Below 60 → rejected.
- Brightness: mean 40–220 → keep. **Recoverable band 20–40** → uploaded and enhanced (CLAHE)
  instead of rejected. Below 20 or above 220 → rejected. Below 60 → apply CLAHE before OCR.
- Both recoverable bands are starting values to tune with eval data.
- Duplicate: perceptual-hash Hamming distance ≥ 10 from last kept frame
- Keyframe rate: max 1/s, min 1000 ms apart; `SERVER_SAMPLE_FPS=1` to match
- OCR keep: confidence ≥ 0.4; below 0.6 → treat as uncertain in answers
- Retrieval: top-5 frames; prefer newer frames when scores tie
- Faces: YuNet score threshold 0.4 (low on purpose: a miss would store a face); face boxes
  padded 0.25 on every side; backup head fraction 0.30 of a `person` box; the pipeline
  re-checks the JPEG about to be stored at 0.3 (max 2 rounds, then the frame is dropped); the
  tests re-detect at 0.3 on the stored image and on the thumbnail

---

## iPhone / Safari gotchas

- Camera, mic, and WebRTC require HTTPS with a certificate the iPhone trusts.
- All iOS browsers use WebKit — testing in Chrome on iPhone changes nothing.
- `speechSynthesis` only works after a user gesture: speak a short silent utterance on the first tap.
- MediaRecorder produces `audio/mp4` (AAC); decode with PyAV before faster-whisper.
- Recording while speaking can reroute audio to the earpiece — stop recording before TTS.
- Use the Screen Wake Lock API while streaming.
- WebGPU needs iOS 26+; always keep the WASM fallback for onnxruntime-web.
- Export YOLO for the browser with `opset=12`.

---

## Accessibility (phone app)

The phone app must be usable without looking at the screen.

- Every control is labelled for VoiceOver (visible text or `aria-label`); no icon-only buttons.
- Large touch targets: the main actions are big and well separated.
- Sound and vibration cues when the app starts listening and when it starts answering.
- Status changes (connecting, live, reconnecting, listening, answering, errors) are announced
  (`aria-live`), in short sentences.

---

## Working conventions

- One module per session. Plan first, then implement with tests.
- Every model sits behind an interface with a mock, so the backend runs without GPU, phone, or
  internet (`VISION_PROVIDER=mock`).
- Load heavy models once in the FastAPI lifespan; never per request.
- CPU/GPU-heavy work goes to the worker queue; API handlers stay non-blocking.
- Type hints everywhere; ruff clean; TypeScript strict.
- Log timings for every pipeline step into `pipeline_events` — the test results depend on it.
- Small commits after each working feature, conventional messages (`feat(processing): ...`).
- Do not add features outside this file without asking.

## Current phase

Week 1 — streaming and memory. Version 0.3.0; all commits are local (Jason pushes).

- **Done:** Day 1 (monorepo, Docker Compose, FastAPI skeleton, both React apps, mkcert
  certificate trusted on the iPhone). Day 2 (live WebRTC stream phone → backend → dashboard,
  verified on the iPhone; the Wed Nov 11 checkpoint was met early and the MediaMTX fallback was
  not needed). Day 3 (keyframe pipeline with face blur, frames API, retention, phone filter
  worker, `server_only` sampling, dashboard timeline) — see `docs/technical/keyframes.md`.
- **Verified on real photos (Nov 11):** 11 consented photos in `backend/tests/fixtures/faces/`
  (git-ignored) pass the face tests since the re-check pass was added.
- **Built, not yet verified on real input:** the phone filter and the dashboard timeline have
  not been checked on the iPhone; stream fps and CPU have not been re-measured with the
  re-check pass; `requirements-gpu.txt` is untested.
- **Specified in this file, not implemented yet:** enhancement and the recoverable bands (rule 3
  step 3; today dark or blurry frames are rejected), OCR, objects and embedding,
  `frames.informative`, the Accessibility section's sound and vibration cues.
