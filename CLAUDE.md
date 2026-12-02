# CLAUDE.md — An AI That Describes the World Out Loud

Course project: Multimedia Database and Image Processing (Université Antonine, Fall 2026–2027).
Solo developer: Jason. Deadline: Dec 2, 2026 (feature freeze Mon Nov 30, moved from Fri Nov 27).

A voice assistant with eyes for blind and visually impaired users. An iPhone sends pictures from
its rear camera to a local server. The server keeps useful frames, reads text (OCR), detects
objects, and stores everything in a multimedia database. The user asks a question by voice and
hears a short, honest answer grounded only in what the camera saw — including things seen
earlier ("What was written on the door I just passed?"). A web dashboard shows the live view,
the frame timeline, and the question/answer history.

**All processing is on the server.** The phone only captures and sends pictures.

**Why Expo Go and a WebSocket:** a custom iPhone build needs a Mac or a paid Apple Developer
account, so the phone app runs in Expo Go. Expo Go cannot load WebRTC, so the phone sends
still pictures over a WebSocket instead of a video track.

---

## Non-negotiable rules (graded — never break these)

1. **Never say something is "safe".** The assistant is a helper, not a replacement for a cane or
   guide dog. Every answer passes through `assistant/safety.py`, which rejects or rewrites answers
   containing "safe", "safely", "sûr", "sans danger", "en sécurité", "آمن" (and variants;
   Lebanese since 0.13.2: "ما في خطر", "مافي شي يخوف", "فيك تقطع", "الطريق سالك", ...).
   Prompt instructions alone are not enough — the post-filter is mandatory.
2. **Admit uncertainty.** When evidence is weak (no relevant frame, low OCR confidence, blurry
   frame, model unsure), answer "I'm not sure" / "Je ne suis pas sûr" plus what *is* known.
   Note: "sûr" in "pas sûr" is allowed — the safety filter must whitelist uncertainty phrases.
3. **No face recognition except the one consenting keeper — and no other unblurred face is
   ever stored or shown.** Detecting that a person is present is fine. Identifying who they
   are is not, with one exception (0.10.0, requested by the instructor, **off by default**):

   **Keeper exception** (`processing/keeper.py`, `docs/technical/keeper.md`). One keeper may be
   enrolled on the dashboard: name, consent checkbox (required), 3 to 5 photos. Only the name
   and one SFace embedding per photo are stored (`keepers`, `keeper_embeddings`); the photos
   never are. While the exception is on, each detected face's embedding is computed in
   memory, compared with the keeper's and discarded — never stored, logged or returned. A face
   stays unblurred only on a very confident match: SFace cosine ≥ 0.50 against at least 2 of
   the enrolled faces, face ≥ 60 px wide, YuNet score ≥ 0.8 (OpenCV recommends 0.363; a false
   match exposes a stranger, a miss only blurs the keeper). Anything else — off, no keeper,
   SFace not loaded, any error — blurs the face as before. The re-check uses the same rule on
   the final JPEG. Answers may name the keeper ("Jason is in front of you"); everyone else is
   "a person". Gemini never gets the keeper's face: live, it gets a copy with the keeper blurred
   too; stored frames have their `keeper_boxes` blurred and re-checked before sending; the name
   goes as text. "Delete keeper" removes the name, the embeddings and every stored frame with
   `keeper_visible`. Known limit: without `API_TOKEN`, anyone on the LAN can enrol or delete the
   keeper. In the rest of this rule, "faces" means every face except a recognised keeper's
   while the exception is on.

   **Stage 1 — store** (`processing/pipeline.py`, fixed order; everything before step 6 happens
   in memory only):
   1. quality and duplicate check on the original picture;
   2. on the ORIGINAL picture: find faces with OpenCV YuNet (`cv2.FaceDetectorYN`) and objects
      with the server's own YOLO — once per picture. The live privacy filter already does this
      for every live picture (YuNet at the 0.3 re-check threshold); the pipeline reuses those
      boxes only when they come from the exact same picture (same frame object, same size).
      If there is no live result for that picture, the pipeline runs its own detection. A frame
      is never stored without one or the other. The same YOLO result gives the object list —
      there is no second inference;
   3. enhancement when the frame is in the recoverable band (CLAHE for dark frames, a light
      unsharp mask for slightly blurry ones — see thresholds). Enhancement does not move
      pixels, so the boxes from step 2 stay valid. A dark frame's sharpness is judged after
      the CLAHE step, because a dark picture always has a low blur score;
   4. blur the faces (boxes padded); as a backup, blur the head area (top ~30%) of every
      `person` box that has no detected face inside — except a box that touches a side edge
      AND the bottom edge with its top in the lower 60 % of the frame (a hand holding
      something up to the camera; `PERSON_HEAD_SKIP_*`). Faces are always blurred. Every
      blurred or skipped region is recorded with its source and score in `pipeline_events`;
   5. re-check on the FINAL image: encode the blurred image, decode those exact JPEG bytes and
      run YuNet again at the re-check threshold; blur anything found (same padding), re-encode
      and check once more — at most 2 rounds. A face still detected after round 2 drops the
      frame (`face_recheck_failed`). This step always runs;
   6. write ONLY that final image (enhanced and blurred) and a thumbnail made from it to
      SeaweedFS, plus the frame row and its object labels;
   7. discard the original. If face or person detection raises or is not available, drop the
      frame — never store it unblurred.

   **Stage 2 — enrichment** (`workers/enrichment.py`, its own worker, after the frame is stored):
   OCR on the enhanced unblurred picture, which is held in memory only in the enrichment queue
   and released as soon as OCR finishes or is skipped; the embedding is computed from the
   STORED blurred image; then `frames.informative` is set and a `frame.enriched` event is sent.
   The queue is small and bounded (4): when it is full the oldest waiting item is dropped, its
   picture is released and `enrichment_skipped` is recorded for that frame. If OCR or the
   embedding fails, the frame stays stored without that data and the failed step is recorded.
   Only face-detection failures drop a frame.

   **What may be written:** no image bytes and no embedding derived from the unblurred picture
   are ever written anywhere. OCR text and object labels read from it are allowed.

   **Live pictures are blurred too.** Every live picture is face-blurred on the server
   (`streaming/live_blur.py`: YuNet at the re-check threshold, same padding, backup head blur;
   no re-check round) before it is sent to a dashboard viewer. If it cannot be blurred
   (detection failed, models not loaded) it is withheld, a `privacy.unavailable` event is
   published and the dashboard shows "privacy filter unavailable" — never the unblurred picture.
   **Any frame sent to a vision model (Gemini) is the blurred one**
   (`StreamManager.latest_blurred_frame()` for live frames; stored frames are already blurred).
   The unblurred original may be used only by local processing on the server (quality, OCR,
   objects) and never leaves it. `tests/streaming/test_live_privacy.py` enforces this,
   including that no module outside local processing reads the original live frame.
   The live view is displayed on the dashboard but never recorded.
   `FramePipeline.ingest` is the only code path that writes images to storage.
   Tests in `tests/processing/test_faces.py` must assert that no stored image contains a
   detectable face.
4. **Keep only what is needed.** Every frame has `expires_at`. The retention job deletes the
   object from SeaweedFS AND the database rows (texts, objects and embeddings go with the
   frame). Default retention: 30 minutes (configurable).
5. **Answer only from evidence.** Never invent text, objects, or layout. If the most recent
   relevant frame is old, say how old instead of pretending it is live.
6. **Short spoken answers.** 1–2 sentences, in the language of the question.
7. **No secrets in git.** `.env`, certificates, API keys, and model weights are git-ignored.

---

## Architecture

```
iPhone (React Native app in Expo Go, Expo SDK 58)
 ├─ expo-camera: one still picture at a time (no shutter sound, no animation), ~2 per second
 ├─ JPEG over WebSocket ──────────► WS /ws/publish ──► still-picture track (memory only)
 ├─ tap to talk: voice question (m4a/AAC, ends on silence) ─► POST /api/questions ──► spoken answer
 └─ settings: server address (LAN IP, hotspot IP or tunnel URL) + access token

backend (FastAPI)
 streaming/   still-picture track, live privacy filter (face blur), MediaRelay, viewer tracks
              original picture ──► LatestFrameGrabber (local processing only)
              blurred picture  ──► dashboard viewers over WebRTC
 workers/     sampler (1 frame per second into the pipeline), analysis queue, enrichment queue,
              retention job
 processing/  quality, face blur + re-check, enhancement, objects (YOLO), OCR (EasyOCR)
 retrieval/   CLIP embeddings (images; multilingual text); text (pg_trgm) + vector (pgvector)
              + recency search
 assistant/   faster-whisper → language → keyword routing → evidence → quota → VisionLLM
              → safety filter → questions / answers / answer_sources
 storage/     S3 client (boto3) → SeaweedFS
 database/    SQLAlchemy 2 async + Alembic → PostgreSQL + pgvector

dashboard (React, Vite): live view (WebRTC viewer), frame timeline, status, events
```

Images live in SeaweedFS (S3-compatible). PostgreSQL stores only object keys + metadata.

**Key design rule:** the live path and the AI path are independent. The dashboard must keep
showing pictures while a model is busy. Never run heavy inference on the asyncio event loop —
use a worker queue / thread or process pool.

### Performance measurements

There is one processing path, so nothing is compared between strategies. What is measured:
picture size and quality against frame rate and upload size (phone), and per-step latency,
worker busy time and CPU (server). Every pipeline step writes to `pipeline_events`.

**Informative frame:** a stored frame with OCR text or at least one detected object. Stored as
the boolean `frames.informative`.

### Question routing (later module)

`assistant/router.py` classifies each transcribed question:
- **now** — "what's in front of me", "qu'est-ce qu'il y a devant moi" → use the latest live
  picture (`latest_blurred_frame()`), or the newest keyframe if it is < 2 s old.
- **past** — "earlier", "before", "I passed", "previous", "tout à l'heure", "avant", "précédent",
  "que j'ai passé" → retrieval over stored frames (time + OCR text + CLIP), top-k frames.
- **repeat** (0.8.1) — "repeat", "say it again", "I didn't hear", "répète", "redis", "je n'ai
  pas entendu" (and no "past" keyword) → the session's last answer is said again word for
  word: no evidence, no model call, no quota (`status = repeated`; `nothing_to_repeat`
  when nothing was answered yet). Migration `0007` allows `intent = repeat`.
- Arabic (0.12.0): the same three intents with Arabic keywords (MSA and Lebanese), matched
  after removing short vowels and unifying alef forms: past — سابقا, في وقت سابق, من قبل,
  قبل قليل, قبل شوي, مررت, مرقت, ...; repeat — أعد, كرر, عيدها, لم أسمع, ما سمعت, شو قلت.
  Language: Arabic script → `ar`. Answers in Modern Standard Arabic.
- Keyword rules ONLY — no model call for routing. A question without a "past" keyword
  (including an ambiguous one) is "now". A "now" question without a live picture at most
  2 s old (or a stored keyframe that recent) gets "I don't have a current view".

### VisionLLM providers (later module)

`assistant/llm/base.py` defines `VisionLLM.answer(question, language, frames, context) -> Answer`.
Implementations: `GeminiProvider` (google-genai SDK) and `MockProvider` (deterministic, for
tests). Chosen by `VISION_PROVIDER`. Ollama is out of scope for now. Providers accept only
`BlurredJpeg` images. Gemini: model from `GEMINI_MODEL` (Jason uses `gemini-3.5-flash-lite`,
free tier 15 per minute / 500 per day); **one request per question; one more ONLY after a 503
(Google overloaded), never on a 429 or any other error, never a third** — the retry waits
0.5 s, needs at least 3 s of the 12 s timeout left and passes the quota checks like any
request (`GEMINI_RETRY_*`). Thinking level: `GEMINI_THINKING_LEVEL` (default minimal since
0.8.1; unset, some short questions took 7–10 s). A 429, timeout or any other error → an honest "I can't answer
right now" in the question's language. `answers.provider_requests` counts the requests. The server refuses BEFORE calling Gemini at
`GEMINI_RATE_PER_MINUTE` (15) requests in 60 s and at `GEMINI_DAILY_LIMIT` (500) requests
since midnight Pacific time (Google's quota day); `/api/system/status` shows
`gemini_requests_today`. Details: `docs/technical/assistant.md`.
Gemini free tier: prompts may be used by Google — send only selected frames, always the blurred
version (rule 3).

---

## Repository layout

```
multimedia-ai/
├── CLAUDE.md
├── README.md
├── CHANGELOG.md
├── .env.example
├── mobile/                Expo SDK 58 app (Expo Go, Expo Router, TypeScript)
│   └── src/{app,components,lib}/     screens: index, settings, tests
├── dashboard/             React + Vite + TypeScript + Tailwind v4 + shadcn/ui
│   └── src/{api,live,timeline,history,status,shell,phone,evaluation,lib,components/ui}/
├── backend/
│   ├── requirements.txt   shared, no torch — install requirements-cpu.txt or requirements-gpu.txt
│   ├── app/
│   │   ├── main.py        FastAPI app, lifespan loads models once
│   │   ├── core/          config (pydantic-settings), logging, events bus, auth (access token)
│   │   ├── api/           routers: auth, sessions, stream, publish, events, frames, system
│   │   │                  questions, phone, keeper
│   │   ├── streaming/     manager.py, stills.py, live_blur.py, tracks.py, grabber.py,
│   │   │                  obstacles.py (0.11.0), phone_settings.py, alerts.py
│   │   ├── processing/    quality.py, faces.py, detect.py, enhance.py, ocr.py, loader.py,
│   │   │                  pipeline.py, keeper.py (keeper exception, 0.10.0),
│   │   │                  world.py (YOLO-World on keyframes, 0.13.0)
│   │   ├── retrieval/     embeddings.py, search.py
│   │   ├── assistant/     language.py, router.py, prompts.py, safety.py, quota.py, service.py,
│   │   │                  llm/{base,gemini,mock}.py (+ stt.py)
│   │   ├── storage/       s3.py
│   │   ├── database/      models.py, session.py, repositories/{sessions,frames}.py
│   │   └── workers/       analysis.py (queue), sampler.py, enrichment.py, retention.py,
│   │                      world.py (0.13.0)
│   ├── alembic/           versions/0001_initial.py … 0009_keeper.py
│   ├── scripts/           publish_stills.py (plays the phone; measures the server),
│   │                      enrich_report.py (scene photos: text read vs ground truth),
│   │                      ask_voice.py (voice chain), evaluate.py + eval_metrics.py
│   └── tests/             api/, processing/, streaming/; fixtures/faces/ and fixtures/scenes/
│                          are git-ignored (consented photos only)
├── models/                download_models.py; weights/ (git-ignored)
├── eval/                  objects.json, retrieval.json, questions.json, synthetic/ (French
│                          signs), make_*.py/.ps1, results/<date>.md (+ voice/, git-ignored)
├── infrastructure/        docker-compose.yml, seaweedfs config, certs/ (git-ignored)
├── docs/                  technical/ and diagrams/ (same base name per module)
└── notes/                 session summaries
```

Names in parentheses are planned and do not exist yet (as of version 0.9.0).

---

## Stack and versions

Installed and in use (exact pins in `backend/requirements*.txt` and the `package.json` files):

- Python 3.11, FastAPI, Uvicorn (HTTPS), Pydantic v2, pydantic-settings
- SQLAlchemy 2 async + asyncpg, Alembic, pgvector, pg_trgm
- aiortc 1.16 + av 18.1 (PyAV): WebRTC to the dashboard viewers (later also audio decoding)
- OpenCV 5.0 (`opencv-python`, not the headless build: Ultralytics depends on it), numpy
- torch 2.15 CPU + torchvision (`requirements-cpu.txt`; `requirements-gpu.txt` holds the CUDA
  build and is not verified yet), Ultralytics YOLO (`yolo11n.pt`, configurable), kept offline
- OpenCV YuNet (`face_detection_yunet_2023mar.onnx`) for face detection (with its 5 landmarks)
- YOLO-World v2 small (`yolov8s-worldv2.pt`, 25.9 MB; vocabulary set offline into
  `yolov8s-worldv2-seesay.pt` by `models/make_world_model.py`) — doors, stairs, paper, signs,
  poles on keyframes (0.13.0), off by default (`WORLD_DETECTION_ENABLED`)
- OpenCV SFace (`face_recognition_sface_2021dec.onnx`, 38.7 MB) — only for the keeper
  exception (0.10.0); without it everyone is blurred
- EasyOCR Arabic (0.13.1): `arabic_g1` (`arabic.pth`, 215 MB), a second recognizer on the same
  boxes while the phone is in Arabic; off by default (`ARABIC_OCR_ENABLED`)
- EasyOCR 1.7 (en, fr; `craft_mlt_25k` + `latin_g2`), installed with `--no-deps` because it
  asks for the headless OpenCV build; its real dependencies are in `requirements.txt`
- sentence-transformers 6 with `clip-ViT-B-32` (image embedding, 512-dim, normalised) and
  `clip-ViT-B-32-multilingual-v1` (question text, same vector space, en + fr)
- google-genai 3.4 (Gemini)
- ElevenLabs text-to-speech over HTTPS (httpx; 0.9.1): `eleven_flash_v2_5`, free plan
  (non-commercial, "Voice by ElevenLabs"); the phone's expo-speech is the fallback
- Arabic speech (0.12.0): `oddadmix/whisper-small-arabic-dialectal` (Apache-2.0, whisper-small
  fine-tuned on Arabic dialects incl. Lebanese — transfer learning), converted to CTranslate2
  int8 (`whisper-small-arabic-dialectal-ct2`, 248 MB; `download_models.py --arabic`), Arabic
  only; English and French stay on `WHISPER_MODEL`
- faster-whisper 1.2 (CTranslate2; `base` 145 MB and `small` 484 MB in `models/weights`);
  measured on the office CPU: base 0.65–1.3 s per question, small 2.5 s — `base` is the
  default (`WHISPER_MODEL`), `small` or larger on the GPU laptop (`docs/technical/voice.md`)
- EasyOCR and CLIP honour `DEVICE` (cpu | cuda) and run fully offline from `models/weights/`
- boto3 against the SeaweedFS S3 endpoint
- Phone: Expo SDK 58 (React Native 0.88, React 19), Expo Router, TypeScript. Only modules
  included in Expo Go: expo-camera, expo-audio, expo-speech, expo-haptics, expo-keep-awake,
  expo-secure-store, react-native-reanimated 4.7, @expo/vector-icons. No native WebRTC module.
  Styling: NativeWind 4.2.7 (Tailwind 3.4, compiled at build time; no native module); colours
  in `mobile/src/lib/palette.json`.
- Dashboard: React 19, Vite 8, TypeScript 6 strict, Vitest, Tailwind CSS v4
  (`@tailwindcss/vite`), shadcn/ui components (Radix, in `src/components/ui/`), lucide-react
- Docker Compose: `pgvector/pgvector:0.8.7-pg17`, `chrislusf/seaweedfs:4.51`

Planned, not installed yet: nothing.

Gemini model name is NOT hard-coded — read `GEMINI_MODEL` from env (pick a free-tier Flash model
in Google AI Studio).

---

## Environment (.env)

```
API_TOKEN=                   # when set, required on every HTTP and WebSocket request
DATABASE_URL=postgresql+asyncpg://mmai:mmai@localhost:5432/mmai
S3_ENDPOINT=http://localhost:8333
S3_ACCESS_KEY=...            S3_SECRET_KEY=...
S3_BUCKET=frames
VISION_PROVIDER=mock         # gemini | ollama | mock (mock until a Gemini key is set)
GEMINI_API_KEY=...           GEMINI_MODEL=...
OLLAMA_URL=http://localhost:11434   OLLAMA_MODEL=qwen3-vl
WHISPER_MODEL=base           DEVICE=cpu        # cpu | cuda
WHISPER_ARABIC_MODEL=whisper-small-arabic-dialectal-ct2    # Arabic questions only (0.12.0)
YOLO_MODEL=yolo11n.pt        MODELS_DIR=models/weights
SERVER_SAMPLE_FPS=1
FRAME_RETENTION_MINUTES=30   RETENTION_INTERVAL_S=60
FACE_SCORE_THRESHOLD=0.4     FACE_BOX_PADDING=0.25     PERSON_HEAD_FRACTION=0.30
PERSON_HEAD_SKIP_HAND_AT_EDGE=true   PERSON_HEAD_EDGE_MARGIN=0.02   PERSON_HEAD_SKIP_TOP_BELOW=0.40
KEEPER_MIN_COSINE=0.50       KEEPER_MIN_MATCHES=2      KEEPER_MIN_FACE_PX=60   KEEPER_MIN_FACE_SCORE=0.8
OBSTACLE_CLASSES=["person","car","bicycle","motorcycle","bus","truck","chair","bench","dog"]
OBSTACLE_MIN_AREA=0.15       OBSTACLE_MIN_GROWTH=0.30  OBSTACLE_GROWTH_PICTURES=3   OBSTACLE_COOLDOWN_S=8
OBSTACLE_APPROACH_MIN_AREA=0.05
WORLD_DETECTION_ENABLED=false WORLD_MIN_CONFIDENCE=0.2  WORLD_WARNING_MAX_AGE_S=4   # 0.13.0
ARABIC_OCR_ENABLED=false                                                           # 0.13.1
FACE_RECHECK_THRESHOLD=0.3   FACE_RECHECK_MAX_ROUNDS=2
PUBLISH_MAX_FRAME_BYTES=4194304   PUBLISH_MAX_SIDE=1920   STREAM_STALL_SECONDS=3
OBJECT_STORE_CONFIDENCE=0.4  ENRICHMENT_QUEUE_SIZE=4
OCR_MAX_SIDE=960             OCR_SCENE_MIN_HAMMING=16  OCR_MAX_INTERVAL_S=10
GEMINI_TIMEOUT_S=12          GEMINI_RATE_PER_MINUTE=15 GEMINI_DAILY_LIMIT=500
GEMINI_RETRY_ON_503=true     GEMINI_RETRY_DELAY_S=0.5  GEMINI_RETRY_MIN_TIME_S=3
GEMINI_THINKING_LEVEL=minimal                          # empty = the model's own default
STT_HINTS_EN=...             STT_HINTS_FR=...          # Whisper hint phrases; empty = none
ELEVENLABS_API_KEY=...       ELEVENLABS_VOICE_ID=EXAVITQu4vr4xnSDxMaL   # empty key: phone voice
ELEVENLABS_MODEL=eleven_flash_v2_5   ELEVENLABS_OUTPUT_FORMAT=mp3_22050_32
ELEVENLABS_TIMEOUT_S=3       ELEVENLABS_DAILY_CHAR_LIMIT=3000
ANALYSIS_WORKERS=1           ANALYSIS_QUEUE_SIZE=8     PROCESSING_THREADS=2
ICE_SERVERS=[]               VIEWER_MAX_WIDTH=640      VIEWER_FPS=15
TLS_CERT=infrastructure/certs/server.pem   TLS_KEY=infrastructure/certs/server-key.pem
```

`.env.example` lists the variables with comments; every one has a default in
`backend/app/core/config.py`.

**Access token:** one shared token. The app sends it as an `Authorization: Bearer` header; the
dashboard signs in once (`POST /api/auth/login`) and gets an HttpOnly cookie. It is never put
in a URL. Leave it empty on a trusted LAN; always set it before using a tunnel.

Ports: backend 8000 (HTTPS), dashboard 5174, Expo dev server 8081, postgres 5432,
seaweedfs S3 8333, ollama 11434.

---

## Commands (Windows / PowerShell)

```powershell
# infrastructure
docker compose -f infrastructure/docker-compose.yml up -d

# backend
cd backend
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements-cpu.txt        # requirements-gpu.txt on the NVIDIA laptop
python ..\models\download_models.py        # model weights (git-ignored)
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000 --ssl-certfile ../infrastructure/certs/server.pem --ssl-keyfile ../infrastructure/certs/server-key.pem
pytest -q
ruff check . ; ruff format .
python -m scripts.publish_stills --seconds 60 --fps 2   # plays the phone; backend must be running
python -m scripts.enrich_report                         # scene photos: text read vs ground truth
python -m scripts.evaluate [--gemini] [--voice ..\eval\voice]   # the evaluation tables

# dashboard
cd dashboard; npm install; npm run dev     # https://localhost:5174
npm run build; npm run lint; npm test

# phone app (Expo Go)
cd mobile; npm install; npx expo start     # scan the QR code with the iPhone
npm run typecheck; npm test; npm run bundle-check

# certificates (once): mkcert -install; mkcert -cert-file server.pem -key-file server-key.pem <LAN-IP> localhost
# then email rootCA.pem to yourself, open the attachment on the iPhone, install the profile, and
# enable it in Settings → General → About → Certificate Trust Settings.
```

Remote access (tunnels) is set up on the GPU laptop only, never on the office PC:
`npx expo start --tunnel` for loading the app, and a Cloudflare quick tunnel
(`cloudflared tunnel --url https://localhost:8000 --no-tls-verify`) for the backend, with
`API_TOKEN` set. Not tested yet.

---

## Database (summary — Alembic is the source of truth)

Exist today (migrations `0001`–`0010`):

- `devices`, `sessions` (start/end/status; `strategy` is always `server_only`)
- `frames` (id uuid, session_id, source, captured_at, received_at, bucket, object_key,
  thumb_key, width, height, size_bytes, blur_score, brightness, phash, enhanced bool,
  informative bool, faces_blurred, status active|deleted, expires_at, keeper_visible bool,
  keeper_boxes jsonb). `blur_score` and `brightness` are the values before enhancement.
  `keeper_boxes`: the padded boxes where the keeper's face is unblurred (0.10.0).
- `detected_objects` (frame_id, label, confidence, bbox jsonb, source yolo|world — 0.13.0)
- `ocr_results` (frame_id, text, confidence, bbox jsonb, language) — GIN trigram index on text
- `frame_embeddings` (frame_id, model, embedding vector(512)) — HNSW cosine index; computed
  from the stored blurred image only
- `pipeline_events` (session_id, frame_id nullable, step, strategy, bytes, duration_ms,
  kept bool, detail jsonb, created_at) — `frame_id` becomes NULL when the frame is deleted, so
  the timings survive retention

- `questions` (session_id SET NULL, text, language, intent now|past|repeat|none, route_keyword,
  input text|voice, asked_at) — kept for the evaluation, they do not expire
- `answers` (question_id, text spoken, model_text before the filter, uncertain, status,
  error, provider, model, provider_requested_at, safety_rewritten, latency jsonb per step,
  tts_chars, tts_credits, tts_bytes for the ElevenLabs voice)
- `answer_sources` (answer_id, frame_id **ON DELETE SET NULL**, kind stored|live,
  captured_at, rank, score, score_parts) — when retention deletes the frame, frame_id
  becomes NULL and rank and score stay; deleting a frame is never blocked
- `keepers` (id, name, consent_at, exception_enabled default false; at most one row) and
  `keeper_embeddings` (keeper_id CASCADE, model, embedding vector(128)) — 0.10.0; the only
  face embeddings ever stored. `alembic downgrade 0008` returns to the 0.9.3 demo schema.

Retention: mark `status=deleted` → delete S3 objects → delete rows. Idempotent; safe to re-run.
The API hides a frame as soon as `expires_at` passes, even before the job runs.

## API

```
GET  /api/auth/check               is a token required / is this request authorized
POST /api/auth/login               dashboard sign-in with the token (sets an HttpOnly cookie)
POST /api/sessions                 start session (returns id, device_id)
WS   /ws/publish?session_id=       phone: one JPEG per message (8-byte capture time + JPEG), acked;
                                   also its settings and the dashboard's changes (0.9.0)
POST /api/stream/watch             dashboard SDP offer → answer (blurred live view over WebRTC)
GET  /api/stream/state             current stream snapshot
WS   /ws/events                    stream, privacy, frame and (later) question events → dashboard
GET  /api/frames                   list (paged, filters: session, time range; expires_at > now)
GET  /api/frames/{id}              detail: the frame, the text read in it, its objects
GET  /api/frames/{id}/image        stored (face-blurred) JPEG, streamed through the backend
GET  /api/frames/{id}/thumb        its thumbnail (no presigned S3 URLs are given to browsers)
GET  /api/frames/search            q, from, to, object, session_id → top 5 with score parts
POST /api/questions                JSON {text, session_id?, lang?} or multipart
                                   {audio .m4a, session_id?, lang?, app_lang?}
POST /api/questions/{id}/timings   the phone's own timings for that answer
GET  /api/questions/history        answers with their source frames and step timings
GET  /api/system/status            models loaded, GPU/CPU/RAM, queue depths, enrichment skipped
GET  /api/system/config            sampling rate, thresholds, publish limits
GET  /api/phone/settings           the phone's reported settings (0.9.0)
PUT  /api/phone/settings           {changes} → sent to the phone, applied, confirmed (token only when API_TOKEN is set)
POST /api/sos                      raise an SOS alert (in memory)   GET /api/sos   active alerts
POST /api/sos/{id}/seen            mark an alert as seen
GET  /api/obstacles/recent         the last 10 obstacle warnings (memory)              (0.11.0)
GET  /api/keeper                   the keeper's state (never the embeddings)          (0.10.0)
POST /api/keeper                   multipart {name, consent, photos 3-5} -> enrol (exception off)
PUT  /api/keeper/exception         {enabled} — the keeper exception on/off (dashboard and phone)
DELETE /api/keeper                 keeper, embeddings and keeper_visible frames deleted
GET  /api/metrics                  aggregates from pipeline_events                       [later]
```

There is no upload endpoint and no WebRTC publish offer: frames enter only through
`WS /ws/publish` and the server's own sampling.

---

## Starting thresholds (tune with eval data, keep in config)

- Blur: variance of Laplacian on 640-px grayscale (long side). Above 100 → keep.
  **Recoverable band 60–100** → lightly sharpened instead of rejected. Below 60 → rejected.
- Brightness: mean 40–220 → keep. **Recoverable band 20–40** → enhanced (CLAHE) instead of
  rejected. Below 20 or above 220 → rejected.
- Both recoverable bands are starting values to tune with eval data.
- Duplicate: perceptual-hash Hamming distance ≥ 10 from last kept frame
- Sampling: the server takes 1 frame per second from the live stream (`SERVER_SAMPLE_FPS=1`)
- Objects: stored when confidence ≥ 0.4 (non-person classes); persons use the detector's own
  threshold because they drive the head-area blur
- OCR keep: confidence ≥ 0.4; below 0.6 → treat as uncertain in answers. EasyOCR's Latin
  model does not say which language a line is in: `language` is "fr" only when the text has
  French-only characters, otherwise empty
- Enrichment queue: 4 waiting frames; the oldest is dropped when it is full
- OCR: on a copy with a 960 px long side (boxes scaled back); only when the scene changed
  since the last frame sent to OCR (hash distance >= 16, a different set of object labels,
  or 10 s passed); otherwise `ocr_skipped_unchanged`, and the embedding still runs
- Retrieval: top-5 frames; prefer newer frames when scores tie. total = 0.4·text (pg_trgm,
  0 without OCR) + 0.4·vector (cosine rescaled 0.15–0.35 → 0–1) + 0.2·recency (half-life
  5 min); best total < 0.35 → weak evidence ("I'm not sure")
- Questions: "now" uses a live picture at most 2 s old; "past" sends at most 5 images
- Faces: YuNet score threshold 0.4 (low on purpose: a miss would store a face); face boxes
  padded 0.25 on every side; backup head fraction 0.30 of a `person` box, skipped for a
  box at a side edge + the bottom edge with its top below 40 % of the height (2 % edge
  margin); the pipeline
  re-checks the JPEG about to be stored at 0.3 (max 2 rounds, then the frame is dropped); the
  tests re-detect at 0.3 on the stored image and on the thumbnail

---

## Phone app (Expo Go) notes

- Measured on the iPhone (Nov 16): `takePictureAsync` takes about 450 ms, so the stream is
  about 2 pictures per second; the network round trip is about 25 ms on Wi-Fi. This is accepted;
  frame-rate tuning is closed.
- The app sends one picture at a time and waits for the server's acknowledgement before taking
  the next. React Native's WebSocket does not report `bufferedAmount` on the iPhone.
- `wss://` to the LAN address works with the mkcert certificate (root CA trusted on the iPhone).
- expo-camera crops each picture to the shape of the camera view on screen: the view must keep
  the sensor's 9:16 shape (clipped by its container) or pictures arrive cropped.
- Haptics do not fire on iOS while the camera is active: the sound cue must work on its own.
- `expo-speech` is silent when the ring/silent switch is on silent unless the audio mode allows
  playback in silent mode (to be confirmed on the device).
- Waiting for an answer: no answer 1.5 s after sending → a soft "thinking" tone repeats
  until it arrives or fails; VoiceOver says "Thinking" once.
- Voice questions (0.8.0): tap to talk. One tap starts listening (VoiceOver says
  "Listening" first, then the rising tone); listening ends after the set silence once speech
  was heard (expo-audio metering, default 1.5 s at -40 dBFS), at the longest question
  (default 15 s) or on a second tap → falling tone, upload. No speech in 5 s → "I didn't hear
  anything", nothing sent. A tap while the answer is spoken stops it; a tap while thinking is
  ignored ("Still thinking"). Silence length, microphone level and longest question are in
  Settings; the Tests screen has a level meter. AAC .m4a mono 16 kHz 32 kbit/s,
  `allowsRecording` switched off before the answer is spoken (else iOS uses the earpiece),
  `playsInSilentMode` on. The server decodes the audio in memory and never stores it. Empty
  or unsure transcript → "I didn't catch that" in the app's language, no model call. Goal:
  answer heard within ~5 s of the end of the question.
- Main screen (0.8.0): small 9:16 camera preview + camera state + Stop/Start in a top strip;
  the Ask area fills the rest. Streaming starts by itself (not after Stop); Settings pauses
  it. Technical numbers are on the Tests screen. While a question is asked or answered, the
  stream's sounds and announcements are held.
- Phone settings from the dashboard (0.9.0): the app reports its settings on the publish
  socket (never the address or the token) and applies `settings.set` at once, then confirms.
  Voice on/off (off: VoiceOver reads the answer), speech rate and volume are phone settings.
- NativeWind: never write a style as a function of `pressed` on a component with a className
  (it is dropped: the Ask area was invisible on the iPhone); a test enforces it.
- ElevenLabs voice (0.9.1): the app asks for it (`tts=1`) only when its voice is on; it plays
  the MP3 from the answer with expo-audio and falls back to expo-speech when there is no
  audio, the player fails or nothing plays within 3 s. Never put the ElevenLabs key in the app.
- SOS (0.9.2): a long press on the Ask area in any state; the keeper's name and number stay
  on the phone (never in the settings report). The call uses a `tel:` link: iOS asks first.
  The SOS speaks with the iPhone voice on purpose (works offline, keeps the countdown timing;
  decided Nov 30).
- Obstacle warnings (0.11.0): the server warns (`obstacle.warning` on the publish socket)
  when a hazard class covers ≥ 15 % of the picture with its centre in the middle third, or its
  box (already ≥ 5 % of the picture) grew ≥ 30 % over 3 pictures; 8 s cooldown per class; phrases en/fr/ar pass the safety
  filter. The phone plays the `obstacle` sound and says the phrase (VoiceOver when running,
  else the phone's voice), never while asking/answering or during an SOS (dropped, not
  queued). Settings → Warnings, on by default, also switchable from the dashboard.
- Arabic style (0.13.2): Settings → Asking → Arabic style, Standard (default) or Lebanese, also
  from the dashboard; reported to the server, which asks Gemini for the Lebanese dialect in
  Arabic script and uses Lebanese fixed sentences ("مش متأكد"), warning phrases and fallback.
- Arabic (0.12.0): Settings → Language → العربية. Spoken and announced messages (states for
  VoiceOver, "I didn't hear anything", SOS, obstacle warnings) are in Arabic; screen labels
  stay English/French (decided by Jason, Nov 30). Arabic text is shown right to left. The
  phone's own voice uses `ar-SA` (needs an Arabic voice on the iPhone; to be checked).
- Keep the screen awake while streaming (`expo-keep-awake`).

---

## Accessibility (phone app)

The phone app must be usable without looking at the screen.

- Every control is labelled for VoiceOver (`accessibilityLabel`, plus a hint where useful); no
  icon-only buttons.
- Large touch targets: at least 64 pt high; the Ask area takes most of the main screen.
- Five states — Ready, Listening, Thinking, Speaking, Problem — each with a colour (black
  text on it, contrast ≥ 7:1, WCAG AAA, tested), an icon, a word, a sound and a VoiceOver
  announcement. The VoiceOver magic tap (two-finger double-tap) = tap the Ask area.
- Text 20 pt and up, following the iPhone's text size (Dynamic Type). Dark theme only.
- Sound and haptic cues for started, stopped, problem, listening and sent.
- Status changes (connecting, live, reconnecting, listening, thinking, errors) are announced
  (`AccessibilityInfo.announceForAccessibility`), in short sentences.

---

## Working conventions

- One module per session. Plan first, then implement with tests.
- Every model sits behind an interface with a mock, so the backend runs without GPU, phone, or
  internet (`VISION_PROVIDER=mock`).
- Load heavy models once in the FastAPI lifespan; never per request.
- CPU/GPU-heavy work goes to a worker queue; API handlers stay non-blocking.
- Type hints everywhere; ruff clean; TypeScript strict.
- Log timings for every pipeline step into `pipeline_events` — the test results depend on it.
- Small commits after each working feature, conventional messages (`feat(processing): ...`).
- Do not add features outside this file without asking.
- Office PC: no tunnels. Downloads are allowed; report anything the network blocks.

## Current phase

Version 1.0.0 (tagged v1.0.0 on main, Dec 2; 0.13.4: one waiting warning and the phone's playback log; 0.13.3: fixes from the iPhone test; 0.13.2: Lebanese Arabic style; 0.13.1: Arabic OCR, off by default; 0.13.0: doors /
stairs / paper with YOLO-World, off by default; 0.12.0: Arabic;
0.11.0: obstacle warnings; 0.10.0: keeper exception, off by default) on branch `feature/keeper-warnings-arabic`, not merged; `main` and the demo tag
`v0.9.3-demo` are 0.9.3. Pushed to
github.com/HoyekJason/seesay. Evaluation
results: `docs/technical/evaluation.md` and `eval/results/`.

- **Done:** monorepo, Docker Compose, FastAPI skeleton, dashboard; keyframe pipeline with face
  blur and re-check, frames API, retention, dashboard timeline; server-only processing; the
  Expo Go app sending still pictures over `WS /ws/publish`; live face blur; reuse of the live
  detection in the pipeline; optional access token; enhancement and the recoverable bands;
  object storage; the enrichment stage (OCR, embedding, `frames.informative`); the dashboard's
  frame detail panel; search (text + meaning + recency, `GET /api/frames/search`); text
  questions (`POST /api/questions`: language, keyword routing, Gemini / mock, quota checked
  before each call, mandatory safety filter, questions / answers / answer_sources stored with
  per-step latency); the dashboard's question history with an ask box.
- **Tried once with Gemini (Nov 17, text questions, simulated phone):** the four target
  questions in English and French were answered (2.6–6.9 s); 4 requests of the daily quota.
- **Verified on the iPhone (Nov 16):** pictures reach the dashboard at about 2 per second,
  13–23 kB each at quality 0.5–0.7, over `wss://` on the office LAN.
- **Verified on real photos:** 11 consented photos in `backend/tests/fixtures/faces/`
  (git-ignored) pass the face tests, with the pipeline's own detection and with reused boxes.
- **Built, not yet verified on the iPhone:** uncropped pictures (9:16 camera view) and the
  camera's size list; plain `ws://`; the 5-minute run; stall and reconnect; speech with the
  silent switch; haptics; a VoiceOver pass (`mobile/README.md`, sections B–G).
  `requirements-gpu.txt` and the tunnels are untested.
- **Known limit (measured Nov 17):** OCR takes about 8 s per 1280×720 frame on the office PC's
  CPU (15 s when the PC is busy). Version 0.5.1 reads a 960 px copy (about 1.7× faster) and
  skips OCR when the scene has not changed, but in a moving scene most stored frames are new
  scenes: the enrichment queue still drops 62–78 % of them (stored without text). Next step:
  the GPU laptop (`docs/technical/gpu-laptop.md`); other options in
  `docs/technical/keyframes.md`.
- **Evaluated (Nov 25):** OCR 71 % of words on 12 real office photos; search hit@1 82 %,
  hit@5 100 %; Gemini 17/20 answers correct, 0 safety claims; 0 faces detectable in stored
  images. French signs and all voice clips are synthetic (best cases); French speech not
  measured. Ground truth to be checked by Jason.
- **Verified on the iPhone (Nov 20–25):** voice questions in English and French reach the
  server and are answered (63 questions); fixed since: the upload (expo-file-system File),
  the spoken answer being cut off, the live picture age; Detect (language) not tried yet.
- **Voice:** server chain with Whisper base and Gemini 2.9 s idle, 4.8 s while streaming
  (median), measured on the PC; on the iPhone an answer was heard 4.9 s after release (Nov
  25). Gemini has slow outliers (7–10 s) and 503s (one retry since 0.6.2). French speech
  not measured (no French voice on this PC).
- **Known limit (Nov 25):** the face re-check at 0.3 sometimes takes text or pictograms for a
  face; once it blurred a whole scene photo, hiding its text from Gemini
  (`docs/technical/evaluation.md`). Decided: the re-check stays exactly as it is; rare
  whole-picture blurs are accepted as a known limit (privacy first).
- **Built, not yet verified on the iPhone (0.8.0):** the redesigned screens (NativeWind in
  Expo Go), tap to talk with silence detection (metering levels unknown on the device), the
  automatic start, the magic tap and the largest text size (`mobile/README.md`, section I).
- **Verified (Nov 29):** on the iPhone, "repeat" without a Gemini call and "pass" heard
  right with the Whisper hints; Gemini with minimal thinking 18/20 correct, model p95 3.0 s
  (was 7.7 s). The 0.8.0 Ask area was invisible on the iPhone (fixed in 0.9.0, to re-check).
  Stored frames arrived at 360×640: the phone's picture size is probably set to 640×480.
- **Built, checked on the PC only (0.9.0):** the dashboard (screenshots at 1366×768 and
  1920×1080, dark and light); phone settings from the dashboard and SOS, end to end with a
  simulated phone; not yet with the iPhone (`mobile/README.md`, section J).
- **Built, checked on the PC only (0.9.1):** the ElevenLabs voice — the free key works (one
  real call and a 10-answer benchmark: delay median 270 ms, p95 569 ms, 32 credits per answer);
  playback and the 3 s fallback on the iPhone not yet heard (`mobile/README.md`, section K).
- **Built, checked on the PC only (0.9.2):** SOS from the phone — long press (1.2 s) or the
  VoiceOver action, spoken 3-2-1 countdown a tap cancels, `POST /api/sos`, call offer to the
  keeper (Settings → Emergency, phone only); not yet on the iPhone (section L).
- **Built, checked on the PC only (0.10.0, branch):** the keeper exception — SFace, enrolment
  and switch on the dashboard, switch on the phone, migration `0009`; tested with the real
  models on the 9 usable face photos (keeper unblurred, looking down blurred, wall faces and 8
  synthetic strangers at 80–400 px blurred) and end to end against the database. `10_02_47`
  is dropped by the re-check with the keeper on (wall faces). Not yet on the iPhone.
- **Built, checked on the PC only (0.11.0, branch):** obstacle warnings — rule and cooldown on
  the live filter's YOLO result, `obstacle.warning` to the phone and the dashboards, phone
  sound + phrase (en/fr/ar) and setting, dashboard panel and switch; unit-tested only, not yet
  on the iPhone (`mobile/README.md`, section M).
- **Verified on the iPhone (Dec 2, 0.13.4):** obstacle warnings (chair, person, door) spoken and
  the thinking tone heard. Known limit: several obstacles close together → warnings one after
  another with some delay, occasionally a phrase cut off a little (`docs/technical/obstacles.md`).
- **Built, checked on the PC only (0.12.0, branch):** Arabic — detection, routing, MSA
  answers, safety filter, the dialectal Whisper model (7 synthetic ElevenLabs clips: WER 0.36
  vs 0.66 for base, 2.5 s median), phone messages and RTL, dashboard RTL, evaluation with 5
  Arabic questions and 5 searches (`eval/results/*-arabic.md`); not yet on the iPhone
  (`mobile/README.md`, section N). OCR does not read Arabic script.
- **Built, measured on the PC (0.13.0, branch, off by default):** YOLO-World on keyframes —
  doors and stairs found on Commons photos, glass doors and paper not; live blur p95 592 ms →
  1572 ms in the server process and 2242 ms in its own one-thread process (4 physical cores,
  no idle one), so `WORLD_DETECTION_ENABLED=false` (`docs/technical/world.md`).
- **Built, measured on the PC (0.13.1, branch, off by default):** Arabic OCR — word recall 5/6
  on 3 synthetic Arabic signs, French unchanged; live blur p95 592 → 1096 ms with the phone in
  Arabic, so `ARABIC_OCR_ENABLED=false` (`docs/technical/arabic-ocr.md`).
