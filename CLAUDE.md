# CLAUDE.md — An AI That Describes the World Out Loud

Course project: Multimedia Database and Image Processing (Université Antonine, Fall 2026–2027).
Solo developer: Jason. Deadline: end of November 2026 (feature freeze Fri Nov 27).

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
   `processing/pipeline.py` is fixed:
   1. analyze the original frame **in memory** (quality, YOLO, OCR, CLIP embedding);
   2. detect faces with OpenCV YuNet (`cv2.FaceDetectorYN`) and blur them; as a backup, blur
      the head area (top ~30%) of every YOLO `person` box that has no detected face inside;
   3. write ONLY the blurred image and blurred thumbnail to SeaweedFS;
   4. discard the original. If face detection raises, drop the frame — never store it unblurred.
   Live frames used for "now" questions are blurred the same way before any model call (Gemini
   or Ollama). The live WebRTC video is displayed on the dashboard but never recorded.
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
| `hybrid_ai` | quality filter + YOLO + upload keyframes with objects | validates, OCR, CLIP (skips YOLO if phone sent objects) |

Every keyframe and pipeline step writes to `pipeline_events` so strategies can be compared
(frames sent, bytes sent, frames kept, per-step latency).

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
├── .env.example
├── mobile-pwa/            React + Vite + TypeScript PWA (iPhone)
│   └── src/{camera,streaming,filtering,detection,voice,ui}/
├── dashboard/             React + Vite + TypeScript
│   └── src/{live,timeline,search,history,status}/
├── backend/
│   ├── app/
│   │   ├── main.py        FastAPI app, lifespan loads models once
│   │   ├── core/          config (pydantic-settings), logging, events bus
│   │   ├── api/           routers: sessions, stream, frames, questions, system
│   │   ├── streaming/     aiortc peer connections, MediaRelay, frame grabber
│   │   ├── processing/    quality.py, enhance.py, detect.py, ocr.py, faces.py, pipeline.py
│   │   ├── retrieval/     embeddings.py, search.py
│   │   ├── assistant/     stt.py, router.py, prompts.py, safety.py, llm/{base,gemini,ollama,mock}.py
│   │   ├── storage/       s3.py
│   │   ├── database/      models.py, session.py, repositories/
│   │   └── workers/       analysis queue, retention job
│   ├── alembic/
│   └── tests/             unit + integration; fixtures/ holds sample frames and audio
├── models/                download scripts + configs (weights git-ignored)
├── eval/                  labeled signs, objects, retrieval queries, answer-accuracy sheet
├── infrastructure/        docker-compose.yml, seaweedfs config, certs/ (git-ignored)
└── docs/                  architecture, test results, presentation material
```

---

## Stack and versions

- Python 3.11, FastAPI, Uvicorn (HTTPS), Pydantic v2, pydantic-settings
- SQLAlchemy 2.0 async + asyncpg, Alembic, pgvector, pg_trgm
- aiortc + av (PyAV) for WebRTC and audio decoding
- OpenCV, Ultralytics YOLO (nano model, configurable), EasyOCR (en, fr; ar optional)
- sentence-transformers: `clip-ViT-B-32` (images) + `clip-ViT-B-32-multilingual-v1` (text) → 512-dim
- faster-whisper (`small` on CPU dev, larger on GPU laptop)
- google-genai (Gemini), Ollama (Qwen3-VL) via HTTP
- boto3 against SeaweedFS S3 endpoint
- Frontends: React 18+, Vite, TypeScript strict, vite-plugin-pwa, onnxruntime-web
- Docker Compose: postgres (pgvector image), seaweedfs

Gemini model name is NOT hard-coded — read `GEMINI_MODEL` from env (pick a free-tier Flash model
in Google AI Studio).

---

## Environment (.env)

```
DATABASE_URL=postgresql+asyncpg://mmai:mmai@localhost:5432/mmai
S3_ENDPOINT=http://localhost:8333
S3_ACCESS_KEY=...            S3_SECRET_KEY=...
S3_BUCKET=frames
VISION_PROVIDER=gemini       # gemini | ollama | mock
GEMINI_API_KEY=...           GEMINI_MODEL=...
OLLAMA_URL=http://localhost:11434   OLLAMA_MODEL=qwen3-vl
WHISPER_MODEL=small          DEVICE=cpu        # cpu | cuda
YOLO_MODEL=yolo11n.pt
STRATEGY=hybrid              SERVER_SAMPLE_FPS=2
FRAME_RETENTION_MINUTES=30
TLS_CERT=infrastructure/certs/server.pem   TLS_KEY=infrastructure/certs/server-key.pem
```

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

# frontends (each folder)
npm install; npm run dev -- --host
npm run build; npm run lint; npm test

# certificates (once): mkcert -install; mkcert -cert-file server.pem -key-file server-key.pem <LAN-IP> localhost
# then AirDrop/serve rootCA.pem to the iPhone, install profile, and enable it in
# Settings → General → About → Certificate Trust Settings.
```

---

## Database (summary — Alembic is the source of truth)

- `devices`, `sessions` (start/end/status, strategy)
- `frames` (id uuid, session_id, captured_at, received_at, bucket, object_key, thumb_key, width,
  height, blur_score, brightness, phash, enhanced bool, status active|deleted, expires_at)
- `detected_objects` (frame_id, label, confidence, bbox jsonb, source phone|server)
- `ocr_results` (frame_id, text, confidence, bbox jsonb, language) — GIN trigram index on text
- `frame_embeddings` (frame_id, model, embedding vector(512)) — HNSW cosine index
- `questions` (session_id, text, language, intent now|past, asked_at)
- `answers` (question_id, text, uncertain bool, provider, model, latency jsonb per step)
- `answer_sources` (answer_id, frame_id, rank, score)
- `pipeline_events` (session_id, frame_id nullable, step, strategy, bytes, duration_ms, kept bool)

Retention: mark `status=deleted` → delete S3 objects → delete rows. Idempotent; safe to re-run.

## API

```
POST /api/sessions                 start session (returns id, strategy)
POST /api/stream/offer             phone SDP offer → answer (publish)
POST /api/stream/watch             dashboard SDP offer → answer (relayed track)
WS   /ws/events                    status, new frames, questions/answers → dashboard
POST /api/frames                   multipart: image + metadata JSON (scores, phash, objects)
GET  /api/frames                   list (paged, filters: session, time range)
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

- Blur: variance of Laplacian on 640-px grayscale > 100
- Brightness: mean 40–220; below 60 → apply CLAHE before OCR
- Duplicate: perceptual-hash Hamming distance ≥ 10 from last kept frame
- Keyframe rate: max 2/s, min 500 ms apart
- OCR keep: confidence ≥ 0.4; below 0.6 → treat as uncertain in answers
- Retrieval: top-5 frames; prefer newer frames when scores tie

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

Week 1 — streaming and memory. Day 1 (Mon Nov 9): monorepo, Docker Compose, FastAPI skeleton,
both React apps, mkcert certificate trusted on the iPhone. Checkpoint Wed Nov 11: live iPhone stream
visible on the dashboard. Fallback if aiortc blocks by Wed night: MediaMTX (WHIP/WHEP) for the
live stream only; everything else unchanged.
