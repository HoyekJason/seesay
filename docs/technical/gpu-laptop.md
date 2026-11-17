# GPU laptop — setup checklist

Goal: run the backend on the NVIDIA laptop with `DEVICE=cuda`, check that the models really
run on the GPU, and measure the enrichment stage there with the same 60-second run as on the
office PC (`keyframes.md`, "OCR load reduced (0.5.1)").

**Status: not done yet.** Nothing in this file has been run on the laptop. `requirements-gpu.txt`
was written on the CPU office PC and is not verified.

Tunnels (`expo start --tunnel`, Cloudflare quick tunnel) belong on this laptop only, never on
the office PC, and always with `API_TOKEN` set. Jason installs `cloudflared` himself.

---

## 1. Before you start

- [ ] NVIDIA driver installed and recent enough for CUDA 13.0 wheels:
      `nvidia-smi` shows the GPU and "CUDA Version: 13.0" or higher in the top-right corner.
      (The PyTorch wheels bring their own CUDA runtime; the CUDA Toolkit is not needed.)
- [ ] Python 3.11 (`py -3.11 --version`), Git, Node.js (for the dashboard), Docker Desktop.
- [ ] Note how much GPU memory is free (`nvidia-smi`): YOLO11n + EasyOCR + CLIP ViT-B/32 need
      about 1.5–2 GB together (estimate, to be confirmed).
- [ ] The repo cloned or copied to the laptop (`main`, version 0.5.1 or later).
- [ ] The model weights: either run `models/download_models.py` (step 3) or copy
      `models/weights/` from the office PC (git-ignored, ~700 MB, the same files on both).
- [ ] `.env` made from `.env.example` (never copied through git). Set `API_TOKEN` before using
      any tunnel.

## 2. Infrastructure

```powershell
docker compose -f infrastructure/docker-compose.yml up -d
docker ps          # mmai-postgres-1 and mmai-seaweedfs-1 "healthy"
```

## 3. Backend with the CUDA build of torch

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-gpu.txt
.\.venv\Scripts\python.exe -m pip install --no-deps easyocr==1.7.2
.\.venv\Scripts\python.exe ..\models\download_models.py
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Things to check while installing (each one is a known risk in `requirements-gpu.txt`):

- [ ] pip resolves `torch==2.14.1+cu130` and `torchvision==0.29.1+cu130` from the PyTorch index.
      The CPU file pins torch **2.15.0**; there was no cu130 wheel for 2.15.0 on Nov 10.
      If one exists now, pin `torch==2.15.0+cu130` and the matching torchvision so both machines
      run the same version, and update this file.
- [ ] pip does not replace the CUDA torch with a CPU one while installing `ultralytics` or
      `sentence-transformers` (step 4 shows it).
- [ ] `pip check` warns only about `opencv-python-headless` (expected: EasyOCR is installed with
      `--no-deps` because the headless build would break Ultralytics).

## 4. Check that CUDA is used

**a) torch sees the GPU:**

```powershell
.\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available(), torch.cuda.get_device_name(0))"
```

Expected: a `+cu130` version, `13.0`, `True` and the GPU's name. `False` → the CPU wheel was
installed, or the driver is too old.

**b) each model runs on it** (models loaded the way the backend loads them):

```powershell
$env:DEVICE = "cuda"
.\.venv\Scripts\python.exe -m pytest -q tests/processing/test_models_real.py
```

Then start the backend with `DEVICE=cuda` in `.env`, and check:

- [ ] `GET /api/system/status` → `"device": "cuda"` and every entry of `models_loaded` is `true`.
      (The `resources.gpu` field is not filled in yet; use `nvidia-smi` instead.)
- [ ] `nvidia-smi` lists the backend's `python.exe` with GPU memory in use, and "GPU-Util"
      rises while frames are enriched.
- [ ] The `ocr` step in `pipeline_events` drops from seconds to well under one second.

What runs where with `DEVICE=cuda`:

| Model | Device |
|---|---|
| YOLO11n (objects, persons) | GPU (`device=` passed to Ultralytics) |
| EasyOCR (`gpu=True`) | GPU |
| CLIP ViT-B/32 | GPU |
| YuNet (faces, live blur, re-check) | **CPU** — OpenCV's pip build has no CUDA; it is small |

## 5. Certificate for the laptop's IP

The iPhone only accepts `wss://` / `https://` from a certificate it trusts, and the certificate
must name the address the phone uses.

```powershell
ipconfig                               # the laptop's Wi-Fi IPv4 address, e.g. 192.168.1.23
mkcert -install                        # creates this laptop's own local CA
cd infrastructure/certs
mkcert -cert-file server.pem -key-file server-key.pem <LAPTOP-IP> localhost 127.0.0.1
mkcert -CAROOT                         # folder with this laptop's rootCA.pem
```

- [ ] The laptop's mkcert CA is a **different** CA from the office PC's. Email its `rootCA.pem`
      to yourself, open it on the iPhone, install the profile (Settings → General → VPN &
      Device Management) and enable full trust (Settings → General → About → Certificate Trust
      Settings). Never copy the CA's private key (`rootCA-key.pem`) between machines.
- [ ] If the laptop's IP changes (another network, hotspot), make the certificate again with
      the new IP.
- [ ] Through a Cloudflare quick tunnel the phone sees Cloudflare's certificate, so the mkcert
      profile is not needed for that address (`cloudflared tunnel --url https://localhost:8000
      --no-tls-verify`).
- [ ] In the app's settings: server address `https://<LAPTOP-IP>:8000` (or the tunnel URL) and
      the token.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --ssl-certfile ../infrastructure/certs/server.pem --ssl-keyfile ../infrastructure/certs/server-key.pem
```

Windows Firewall: allow Python on the private network when it asks (port 8000).

## 6. The measurement to run there

The same runs as on the office PC, so the tables can be put side by side. Close other heavy
programs first and note what was running.

```powershell
# A — the 11 office photos in a loop (copy backend/tests/fixtures/faces/ from the office PC;
#     consented photos, git-ignored: copy them by hand, never through git)
.\.venv\Scripts\python.exe -m scripts.publish_stills --images tests/fixtures/faces --seconds 60 --fps 2
```

B — slow pan: the 110-picture pan was made in a temporary folder on the office PC and was not
kept; make it again from the face photos (each photo → 10 pictures, an 80 % crop moving from
left to right, 1280×720, JPEG quality 85) and run the same command with `--images <that folder>`.

Report for each run (all printed by the script):

- [ ] backend CPU (median), live blur ms (median / p95), capture → blurred picture ready
- [ ] pipeline worker busy, enrichment worker busy
- [ ] stored / enriched; **OCR read / skipped as unchanged / skipped because the queue was full**
- [ ] frame stored → frame enriched (median / p95); `ocr` and `embedding` ms (median / p95)
- [ ] GPU name and memory used (`nvidia-smi` during the run)

Then one run with `OCR_MAX_SIDE=0` (full-size OCR) to see whether the 960 px copy is still
needed on the GPU; full size reads small text better.

If the GPU keeps up (queue-full skips near 0), the scene rule could be loosened there
(`OCR_SCENE_MIN_HAMMING`, `OCR_MAX_INTERVAL_S`); that is a decision to make from these numbers.

## 7. Also to test on the laptop (from the open list)

- [ ] `npx.cmd expo start --tunnel` loads the app on the iPhone over the tunnel.
- [ ] Cloudflare quick tunnel to the backend with `API_TOKEN` set: the app connects, the
      dashboard signs in, and requests without the token get 401.
