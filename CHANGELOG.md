# Changelog

## 0.1.0 — unreleased (Week 1, Day 1)

- chore: root config — `.gitattributes` (LF), `.gitignore`, `.env.example`, README.
- feat(infrastructure): Docker Compose with PostgreSQL 17 + pgvector 0.8.7 and a single SeaweedFS
  4.51 container (`weed server -s3`) that creates the `frames` bucket on startup.
- feat(backend): FastAPI skeleton (Python 3.11) with settings, `GET /api/system/status`
  (database + storage checks, CPU/RAM) and `GET /api/system/config`; Alembic migration `0001`
  (extensions `vector`, `pg_trgm`; tables `devices`, `sessions`).
