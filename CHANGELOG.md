# Changelog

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
