# Changelog

## 0.2.0 — unreleased (Week 1, Day 2: live streaming)

- feat(streaming): WebRTC with aiortc 1.16 — `POST /api/sessions`, `POST /api/stream/offer`
  (one publisher, a new offer replaces the old one), `POST /api/stream/watch` (any number of
  viewers, each following the current publisher across phone stop/start), `WS /ws/events`
  (publisher/viewer events, fps and resolution every 2 s), `LatestFrameGrabber` (newest
  full-resolution frame in memory only). Viewer copies are downscaled to `VIEWER_MAX_WIDTH`
  (long side, default 640) at `VIEWER_FPS` (default 15). `ICE_SERVERS` configurable, empty by
  default. `/api/system/status` reports backend process CPU.
- fix(streaming): per-viewer scaler — sharing PyAV's frame-cached swscale context between
  viewer threads crashed the backend; frame pacing on a fixed schedule (15 fps, was 12–13.5).
- feat(mobile-pwa): rear camera (ideal 1280×720 @ 30) streamed over WebRTC; Start/Stop button,
  status line, clear messages for insecure page / no camera / permission denied / camera busy;
  auto-reconnect to the same session with backoff; Screen Wake Lock while streaming.
- feat(dashboard): live view with connection state, fps and resolution (getStats), automatic
  reconnect; stream event log from `/ws/events`.
- docs: `docs/technical/streaming.md`, `docs/diagrams/streaming.md`.

## 0.1.0 — unreleased (Week 1, Day 1)

- chore: root config — `.gitattributes` (LF), `.gitignore`, `.env.example`, README.
- feat(infrastructure): Docker Compose with PostgreSQL 17 + pgvector 0.8.7 and a single SeaweedFS
  4.51 container (`weed server -s3`) that creates the `frames` bucket on startup.
- feat(backend): FastAPI skeleton (Python 3.11) with settings, `GET /api/system/status`
  (database + storage checks, CPU/RAM) and `GET /api/system/config`; Alembic migration `0001`
  (extensions `vector`, `pg_trgm`; tables `devices`, `sessions`).
- feat(mobile-pwa): React 19 + Vite 8 + TypeScript 6 (strict) PWA scaffold on port 5173 with
  HTTPS (mkcert) and a proxy to the backend; Day 1 screen checks secure context, camera and server.
- feat(dashboard): React 19 + Vite 8 + TypeScript 6 (strict) dashboard on port 5174 with HTTPS and
  a backend proxy; system status panel (services, CPU/RAM, strategy) polling every 5 s.
