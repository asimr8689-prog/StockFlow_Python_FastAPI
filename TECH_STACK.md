# Technology Stack

| Layer | Technology | Version policy |
|---|---|---|
| Language | Python | 3.12+ (code uses PEP 695 generics); Docker/CI use 3.13 |
| Web framework | FastAPI | `>=0.115,<1.0` |
| ASGI server | Uvicorn (`[standard]`) | `>=0.32,<1.0` |
| Validation / settings | Pydantic v2, pydantic-settings | `>=2.9,<3` / `>=2.6,<3` |
| ORM | SQLAlchemy 2.x (typed `Mapped[...]` models) | `>=2.0.36,<2.1` |
| Migrations | Alembic | `>=1.14,<2` |
| Database driver | psycopg 3 (binary) | `>=3.2,<4` |
| Database | PostgreSQL | 16 (Docker/CI), 14+ supported |
| Cache / rate-limit store | Redis + redis-py | Redis 7, redis-py `>=5.2,<8` |
| Tokens | PyJWT | `>=2.10,<3` |
| Password hashing | argon2-cffi (Argon2id) | `>=23.1,<26` |
| Tests | Pytest, pytest-cov, HTTPX (FastAPI `TestClient`) | see `requirements-dev.txt` |
| Lint / format / types | Ruff, mypy (+ pydantic plugin) | |
| Containers | Docker, Docker Compose | |
| CI | GitHub Actions | |

## About the version pins

Dependencies use **compatible-release ranges** with a lower bound on a known-good release and an upper bound before the next major version. This picks up security fixes while blocking breaking upgrades. The exact versions installed were not resolved while the project was being written, because the build environment had no package access. After the first successful `pip install`, freeze the result for reproducible builds:

```bash
pip freeze > requirements.lock
```

## Why these choices

**FastAPI.** It gives typed request and response models, automatic OpenAPI/Swagger docs, and dependency injection. Authentication, permissions and the DB session are all dependencies, so every endpoint declares exactly what it needs.

**Synchronous SQLAlchemy 2.x on FastAPI's threadpool.** The critical paths are short transactions with row locks. Sync sessions are simpler to reason about and test, and FastAPI runs sync endpoints in a worker thread pool. Async SQLAlchemy would add complexity without a measurable gain at this scale.

**PostgreSQL.** The design depends on its features: `SELECT … FOR UPDATE` row locks, `INSERT … ON CONFLICT DO NOTHING`, `CHECK` constraints, `JSONB` for audit diffs, and `COUNT(*) FILTER (WHERE …)` for single-pass reports.

**Alembic.** The schema is versioned and reviewable. Naming conventions give every constraint a deterministic name. A test compares the migrated database with the models.

**JWT + opaque refresh tokens.** Access tokens are stateless and short-lived (15 min). Refresh tokens are random strings, stored only as SHA-256 hashes, rotated on every use, and reuse is detected. Each access token is bound to a login session (`sid`), so logout takes effect immediately. A `token_version` counter invalidates tokens after a password or role change.

**Argon2id.** The current OWASP-recommended password hashing algorithm: memory-hard and resistant to GPU cracking. Hashes are upgraded automatically on login if the parameters change.

**Redis.** Used for catalog and report caching (with namespace-version invalidation) and for rate-limit counters shared across API instances. The app degrades gracefully if Redis is down: the cache misses and the rate limiter fails open, with a log entry.

**In-process background tasks (FastAPI `BackgroundTasks`) instead of Celery/RQ.** The async work here (low-stock alerts, PO events) is short, non-critical and re-derivable. A missed alert is re-evaluated on the next stock movement, so a broker and worker fleet are not justified yet. The `Notifier` protocol is the place to plug in e-mail, webhooks or a durable queue later.

**Pytest + real PostgreSQL in tests.** Locking, constraints and `ON CONFLICT` cannot be tested faithfully on SQLite. The suite runs against a dedicated `_test` database, built with the real migration.

**Ruff + mypy.** Fast linting (including flake8-bandit security rules) and formatting in one tool, plus static type checking of the application package.
