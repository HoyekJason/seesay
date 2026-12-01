# An AI That Describes the World Out Loud

A voice assistant with eyes for blind and visually impaired users. An iPhone sends pictures from
its rear camera to a local server that keeps useful frames, reads text, detects objects and
stores everything in a multimedia database. The user asks a question by voice and hears a short
answer grounded only in what the camera saw.

Course project: Multimedia Database and Image Processing (Université Antonine, Fall 2026–2027).
Design, rules and conventions: see [CLAUDE.md](CLAUDE.md).

> This assistant is a helper, not a replacement for a cane or a guide dog. It never says something
> is "safe", it says when it is not sure, and it never identifies people.

**All processing is on the server.** The phone only captures and sends pictures.

**Why Expo Go and a WebSocket:** a custom iPhone build needs a Mac or a paid Apple Developer
account, so the phone app runs in Expo Go. Expo Go cannot load WebRTC, so the phone sends still
pictures over a WebSocket; the server turns them into the live view the dashboard watches.

## Layout

| Folder | What |
|---|---|
| `mobile/` | React Native app for the iPhone, run in Expo Go — see [mobile/README.md](mobile/README.md) |
| `dashboard/` | React dashboard (live view, timeline, status) — port 5174 |
| `backend/` | FastAPI server (stream, face blur, storage pipeline) — port 8000 (HTTPS) |
| `infrastructure/` | Docker Compose: PostgreSQL + pgvector (5432), SeaweedFS S3 (8333) |
| `models/` | Model download script (weights are git-ignored) |
| `docs/` | Technical notes and diagrams per module |

## Quick start (Windows / PowerShell)

```powershell
# 0. config: copy and fill in (S3 keys are any strings you choose)
Copy-Item .env.example .env

# 1. certificates (once) — see "HTTPS certificates" below

# 2. infrastructure (creates the "frames" bucket automatically)
docker compose -f infrastructure/docker-compose.yml up -d

# 3. backend (Python 3.11)
cd backend
py -3.11 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements-cpu.txt         # requirements-gpu.txt on the NVIDIA laptop
python ..\models\download_models.py         # model weights into models/weights (git-ignored)
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000 --ssl-certfile ../infrastructure/certs/server.pem --ssl-keyfile ../infrastructure/certs/server-key.pem
pytest -q

# 4. dashboard
cd dashboard; npm install; npm run dev      # https://localhost:5174

# 5. phone app (Expo Go on the iPhone, same network)
cd mobile; npm install; npx expo start      # scan the QR code with the iPhone camera
```

In the app, open Settings and enter the server address, for example
`https://192.168.40.101:8000`. No phone at hand? `python -m scripts.publish_stills` (in
`backend/`) plays the phone.

## HTTPS certificates

The backend and the dashboard use HTTPS with a certificate the iPhone trusts.

```powershell
mkcert -install
cd infrastructure/certs
mkcert -cert-file server.pem -key-file server-key.pem <LAN-IP> localhost 127.0.0.1
mkcert -CAROOT        # folder that holds rootCA.pem
```

Email `rootCA.pem` to yourself, open the attachment on the iPhone, install the profile in
Settings → General → VPN & Device Management, then enable it in Settings → General → About →
Certificate Trust Settings.

## Access token and remote access

- `API_TOKEN` in `.env` is empty by default: fine on a trusted LAN. When it is set, every HTTP
  and WebSocket request needs it — the app has a field for it in Settings, the dashboard asks
  for it once.
- Tunnels are for the GPU laptop only, never the office PC, and always with `API_TOKEN` set:
  `npx expo start --tunnel` to load the app, and a Cloudflare quick tunnel to the backend
  (`cloudflared tunnel --url https://localhost:8000 --no-tls-verify`), whose URL goes into the
  app's server address. Not tested yet.

## Health checks

- `GET https://localhost:8000/api/system/status` — database, storage, CPU/RAM, `models_loaded`
  (`yunet`, `yolo`, `easyocr`, `clip`), `queue_depth` (frames waiting for analysis) and
  `enrichment_queue_depth` / `enrichment_skipped` (frames waiting for, or stored without, text
  reading). Without the face and object models the backend still runs, but it stores no frames
  and withholds the live view. Without the text or embedding model, frames are stored without
  text or without an embedding.
- `GET https://localhost:8000/api/stream/state` — the live stream: rate, picture size, frame
  age, stalled, privacy filter.

## Questions (text for now)

Ask in the dashboard's Questions box, or:

```powershell
curl.exe -k -X POST https://localhost:8000/api/questions -H "Content-Type: application/json" -d '{\"text\": \"What was written on the wall earlier?\"}'
```

`VISION_PROVIDER=mock` answers without any model (and spends no Gemini quota). With
`VISION_PROVIDER=gemini`, set `GEMINI_API_KEY` and `GEMINI_MODEL`; each question is at most one
Gemini request, and the server refuses before calling Gemini at 15 per minute and at
`GEMINI_DAILY_LIMIT` per day (`gemini_requests_today` in `/api/system/status`). Every answer
passes the safety filter. Details: `docs/technical/assistant.md`.

## Obstacle warnings (0.11.0)

While streaming, the server looks at each live picture's object list (the same YOLO result as
the privacy filter). It warns when a person, car, bicycle, motorcycle, bus, truck, chair, bench
or dog fills at least 15 % of the picture near the middle, or its box (already at least 5 % of
the picture) grew by 30 % over the last 3 pictures. Each kind waits 8 s before it can warn again. The phone plays three bright beeps and
says a short phrase ("Car ahead.", "Person coming closer.") in its language, never while a
question is asked or answered. Phone: Settings → Warnings → Obstacle warnings (on by default),
also switchable from the dashboard. The dashboard lists the recent warnings. It is a helper, not
a replacement for a cane or a guide dog. Details: `docs/technical/obstacles.md`.

## Doors, stairs and paper (0.13.0, off by default)

`WORLD_DETECTION_ENABLED=true` runs YOLO-World (small) on the stored keyframes, about once a
second, on its own worker: doors, stairs, poles, paper and signs are stored for search, and
doors, stairs and poles warn like the other obstacles ("Door ahead.", "Stairs ahead."). Glass
doors and paper are not detected on the test photos. Off by default because it slowed the live
view on the office PC (live blur p95 592 → 1572 ms inside the server, 2242 ms in its own
one-thread process: 4 physical cores, none idle); see
`docs/technical/world.md`. The dashboard's status panel shows whether it is on.

Trade-off: a door or stairs warning comes from a keyframe that has been stored and analysed
first, so **on this CPU it can be up to 4 s old** (`WORLD_WARNING_MAX_AGE_S=4`; measured 2.5-3.5
s). On a GPU it is expected to be under 1 s (not measured yet). Live warnings (person, car,
chair, ...) come from every live picture and are not delayed like this.

## Arabic OCR (0.13.1, off by default)

`ARABIC_OCR_ENABLED=true` reads Arabic text too, while the phone's language is Arabic: a
second EasyOCR recognizer (Arabic + English) re-reads the text boxes the normal pass found. On
three synthetic Arabic signs it read 5 of 6 words. Off by default because it slowed the live
view on the office PC (live blur p95 592 → 1096 ms) and can take up to 39 s on a page full of
handwriting; see `docs/technical/arabic-ocr.md`.

## Privacy

- **Faces are blurred before storage.** The server checks every frame for faces and persons and
  writes only the blurred image and a thumbnail made from it. The stored file is checked again
  before it is written; if a face is still detectable, the frame is dropped.
- **One exception, off by default: the keeper (0.10.0).** Requested by the course instructor.
  One person (the user's keeper) can be enrolled on the dashboard with their name, their
  consent (a required checkbox) and 3 to 5 photos. Only the name and one face embedding per
  photo are stored — never the photos. While the "Keeper exception" is on, a face that matches
  the keeper with very high confidence (SFace cosine ≥ 0.50 against at least 2 of the enrolled
  faces, face ≥ 60 px, YuNet score ≥ 0.8; OpenCV's own threshold is 0.363) stays unblurred in
  the live view and in stored frames, and answers may say the keeper's name ("Jason is in front
  of you"). Every other face is compared in memory, discarded at once and blurred as before:
  nobody else's face embedding is ever kept, and nobody else is ever named — strangers are "a
  person". Off, no keeper, or any doubt: everyone is blurred. "Delete keeper" removes the name,
  every embedding and every stored frame that showed the keeper.
- **Known limit:** like every endpoint, enrolling, switching and deleting the keeper need the
  access token only when `API_TOKEN` is set. Without a token, anyone on the same network can
  enrol or delete the keeper.
- **The live view is blurred too, and never recorded.** Each live picture is face-blurred on
  the server before the dashboard gets it; if it cannot be blurred it is withheld and the
  dashboard shows "privacy filter unavailable". Only the newest picture is held in memory.
- **The unblurred original never leaves the server.** It is used only by local processing
  (quality, text reading, objects) and is never written to disk. Text is read from it in
  memory; the stored text and object labels are all that remain of it. Embeddings are computed
  from the stored blurred image, never from the original.
- **30-minute retention.** A stored frame expires after `FRAME_RETENTION_MINUTES` (default 30);
  a job then deletes the image, the thumbnail and the database rows.
- **Gemini** receives the question and the few frames selected for it — always the blurred
  version, for stored and for live frames, with the keeper's face blurred too (the keeper's
  name goes as text). On the free tier Google may use prompts, so no face is ever sent.

### Keeper exception for the demo

1. Phone: Settings → Camera → Picture size **1280 × 720**, then Save (at 640 × 480 a face is
   usually under the 60 px needed for recognition, so the keeper stays blurred).
2. Dashboard → **Keeper** panel: type the name, choose 3 to 5 photos with one large, clear
   face each (looking at the camera), tick the consent box, **Enrol keeper**.
3. Switch **Keeper exception** on (dashboard Keeper panel, or the phone: Settings → Keeper
   exception). The live view now shows the keeper's face; "What's in front of me?" may answer
   "Jason is in front of you".
4. After the demo: switch it off, or **Delete keeper** to remove everything.
- **Questions and answers are kept** for the evaluation (text only; no audio is stored). When a
  frame an answer used expires, the answer keeps its rank and score but no longer points to it.

## Arabic (0.12.0)

Settings → Language → العربية (or Detect). Arabic questions are transcribed by
`oddadmix/whisper-small-arabic-dialectal`, whisper-small **fine-tuned** on Arabic dialects
including Lebanese: a **transfer-learning** example (a multilingual model adapted to one
language family with little data). English and French stay on Whisper base. Answers are in
Modern Standard Arabic, spoken by ElevenLabs; the phone's spoken and announced messages are in
Arabic too (screen labels stay English/French) and Arabic text is shown right to left on the
phone and the dashboard. Search needs no change: the multilingual CLIP text encoder was trained
by **knowledge distillation** (a multilingual student copies the English CLIP teacher's
vectors for translated sentences), so Arabic queries find the same images. Model:
`python models\download_models.py --arabic` (967 MB download, converted to 248 MB int8, the
original deleted). Details and measurements: `docs/technical/voice.md`.

**Arabic style (0.13.2):** Settings → Asking → Arabic style: Standard (Modern Standard Arabic,
the default) or Lebanese — answers in the Lebanese dialect, in Arabic script, and Lebanese
versions of the app's own sentences. The safety filter also removes Lebanese ways of saying
something is safe ("ما في خطر", "فيك تقطع", ...).

## Voice

Spoken answers use the voice of [ElevenLabs](https://elevenlabs.io) when the server has an
`ELEVENLABS_API_KEY` (free plan, non-commercial use). **Voice by ElevenLabs.** Without a key,
or when ElevenLabs does not answer within 3 s, the phone speaks with its own voice.
