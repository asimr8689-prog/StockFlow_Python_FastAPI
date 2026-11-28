# Deployment Guide

> **Status: not deployed.** No public URL exists for this project. This guide describes how it *would* be deployed.

## Production checklist

1. **Secrets** come from the platform's secret store (never from a committed file):
   - `JWT_SECRET_KEY`: 64+ random characters (`python -c "import secrets; print(secrets.token_urlsafe(64))"`). The app refuses to start in production with a placeholder.
   - `DATABASE_URL`: managed PostgreSQL with TLS (`?sslmode=require`).
   - `REDIS_URL`: managed Redis (`rediss://` for TLS).
2. `ENVIRONMENT=production`, `DEBUG=false`, `ALLOW_PUBLIC_REGISTRATION=false`, `CORS_ORIGINS` = your frontend origin(s) only.
3. Build the **production image** (no dev tools): `docker build -t stockflow-api:<git-sha> .`
4. Run migrations **once per release**, before the new version takes traffic. Either use a one-off job: `docker run --rm -e ... stockflow-api:<sha> alembic upgrade head`, and set `RUN_MIGRATIONS=false` on the web containers so several replicas never migrate concurrently. Or keep `RUN_MIGRATIONS=true` with a single replica.
5. Run behind a TLS-terminating reverse proxy or load balancer. Uvicorn is started with `--proxy-headers`, so restrict `--forwarded-allow-ips` to the proxy's address range in production.
6. Health checks: liveness `GET /health`, readiness `GET /health/ready` (503 when the database is unreachable).
7. Create the first administrator with a one-off script or SQL against the new database. **Do not run `scripts/seed.py` in production**; it refuses to when `ENVIRONMENT=production`.
8. Logs are JSON on stdout. Ship them to the platform's log service and alert on `level=ERROR` and `low_stock_alert` events.
9. Back up PostgreSQL (managed point-in-time recovery). Redis holds only cache and rate-limit data and needs no backup.

## Example target: container platform (Render / Railway / Fly.io / Azure Container Apps / AWS ECS)

```
GitHub push ─► GitHub Actions CI (lint, mypy, migrations, tests)
            └► build image ─► registry (GHCR/ECR) ─► migration job ─► rolling deploy of API containers
                                                                       ├─ managed PostgreSQL
                                                                       └─ managed Redis
```

Typical sizing to start: 2 API containers (0.5 vCPU / 512 MB each), PostgreSQL with 1 vCPU / 2 GB, Redis with 256 MB.

## Scaling notes

- The API is stateless, so scale it horizontally. Rate-limit counters and the cache are shared through Redis.
- Database connection usage per container is `DATABASE_POOL_SIZE + DATABASE_MAX_OVERFLOW`. Keep the total across replicas below the PostgreSQL connection limit, or put PgBouncer (transaction pooling) in front.
- Background tasks run in-process. If notification delivery becomes critical (e.g. real e-mails), move `Notifier` implementations onto a durable queue (RQ/Celery/SQS) without changing the services.
