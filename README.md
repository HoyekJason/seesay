# An AI That Describes the World Out Loud

A voice assistant with eyes for blind and visually impaired users. An iPhone streams its rear camera
to a local server that keeps useful frames, reads text, detects objects and stores everything in a
multimedia database. The user asks a question by voice and hears a short answer grounded only in what
the camera saw.

Course project: Multimedia Database and Image Processing (Université Antonine, Fall 2026–2027).
Design, rules and conventions: see [CLAUDE.md](CLAUDE.md).

> This assistant is a helper, not a replacement for a cane or a guide dog. It never says something
> is "safe", it says when it is not sure, and it never identifies people.

## Layout

| Folder | What |
|---|---|
| `mobile-pwa/` | React PWA for the iPhone (camera, voice) — port 5173 |
| `dashboard/` | React dashboard (live stream, timeline, history) — port 5174 |
| `backend/` | FastAPI server (processing, retrieval, assistant) — port 8000 (HTTPS) |
| `infrastructure/` | Docker Compose: PostgreSQL + pgvector (5432), SeaweedFS S3 (8333) |
| `models/` | Model download scripts (weights are git-ignored) |
| `eval/` | Evaluation data and sheets |
| `docs/` | Architecture, test results, presentation |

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
python ..\models\download_models.py         # YuNet + YOLO weights into models/weights (git-ignored)
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000 --ssl-certfile ../infrastructure/certs/server.pem --ssl-keyfile ../infrastructure/certs/server-key.pem
pytest -q

# 4. frontends (each folder)
cd mobile-pwa; npm install; npm run dev     # https://<LAN-IP>:5173
cd dashboard;  npm install; npm run dev     # https://localhost:5174
```

The frontends proxy `/api` and `/ws` to the backend, so the iPhone only talks to one origin.

## HTTPS certificates

Camera, microphone and WebRTC need HTTPS with a certificate the iPhone trusts.

```powershell
mkcert -install
cd infrastructure/certs
mkcert -cert-file server.pem -key-file server-key.pem <LAN-IP> localhost 127.0.0.1
mkcert -CAROOT        # folder that holds rootCA.pem
```

Email `rootCA.pem` to yourself, open the attachment on the iPhone, install the profile in
Settings → General → VPN & Device Management, then enable it in Settings → General → About →
Certificate Trust Settings.

## Health checks

- `GET https://localhost:8000/api/system/status` — database, storage, CPU/RAM, `models_loaded`
  (`yunet`, `yolo`) and `queue_depth` (frames waiting for analysis). If a model is not loaded the
  backend still streams, but it stores no frames until the weights are downloaded.
- `GET https://localhost:8000/api/system/config` — strategy and thresholds for the phone

## Privacy

- **Faces are blurred before storage.** The server checks every frame for faces and persons and
  writes only the blurred image and a thumbnail made from it. If detection fails, the frame is
  dropped. Nobody is ever identified.
- **30-minute retention.** A stored frame expires after `FRAME_RETENTION_MINUTES` (default 30);
  a job then deletes the image, the thumbnail and the database rows.
- **The live view is blurred too, and never recorded.** Each live picture is face-blurred on
  the server before the dashboard gets it; if it cannot be blurred it is withheld and the
  dashboard shows "privacy filter unavailable". Only the newest picture is held in memory.
- **The unblurred original never leaves the server.** It is used only by local processing
  (quality, text reading, objects, embedding).
- **Gemini** receives the question and the few frames selected for it — always the blurred
  version, for stored and for live frames. On the free tier Google may use prompts, so nothing
  unblurred is ever sent.
