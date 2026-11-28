# StockFlow – Inventory Management & Warehouse REST API

StockFlow is a backend for businesses that keep stock in more than one warehouse. It manages products, categories, suppliers and warehouses. It tracks stock levels with a full movement ledger, moves stock between warehouses atomically, runs purchase orders from draft to received, and provides inventory reports. Every protected operation is secured with JWT authentication and role-based access control.

It is Backend Project 01 (Portfolio ID 05) of my software engineering portfolio, built with **Python, FastAPI, PostgreSQL, SQLAlchemy 2, Alembic, Redis, Pytest and Docker**.

> **Project status: implementation complete, test suite not yet executed.**
> The code, migration, seed data, 171 automated test cases, Docker setup and CI workflow are all written. The code passes `ruff` lint and format checks and compiles cleanly. The test suite and `mypy` have **not been run yet**, because the environment it was built in could not install the project dependencies. Run `docker compose exec api pytest` (see below) to execute it. See [FEATURES.md](FEATURES.md) for the per-feature status.

---

## Main features

- **Authentication:** login (JSON and OAuth2 form for Swagger), short-lived JWT access tokens, rotating refresh tokens with reuse detection, logout and logout-all, password change, optional self-registration.
- **RBAC:** three roles (`admin`, `inventory_manager`, `staff`) with a permission matrix enforced on every endpoint. Staff only see the warehouses they are assigned to.
- **Catalog:** products (unique SKU, cost and selling price, reorder level, image URL, archive), categories (delete only when unused), suppliers (archive, contact details, supplier–product links, purchase history).
- **Warehouses:** create, update, activate/deactivate (blocked while the warehouse still holds stock), inventory overview.
- **Inventory:** stock in, stock out, counted adjustments, multi-line transfers, availability checks, low-stock detection and an immutable movement ledger that records who did what and why.
- **Integrity:** no negative stock (application check plus a DB `CHECK` constraint), row-level locking (`SELECT … FOR UPDATE`), deterministic lock ordering (no deadlocks), all-or-nothing transfers.
- **Purchase orders:** draft → submitted → approved → partially received → received, plus rejected and cancelled. Partial receipts, duplicate-receipt protection and goods booked through the stock ledger.
- **Reports:** overview totals, stock valuation, low and out-of-stock, warehouse summaries, movement and purchase-order summaries with date filters.
- **Audit log:** actor, action, entity, before/after changes, IP and request ID. Secrets are stripped.
- **Platform:** Redis caching with versioned invalidation, background low-stock and PO notifications, auth rate limiting, idempotency keys, structured JSON logs, request IDs, security headers, body-size limit, health and readiness probes.

## Technology stack

| Concern | Choice |
|---|---|
| Language / framework | Python 3.12+ (Docker image uses 3.13), FastAPI, Pydantic v2, Uvicorn |
| Database | PostgreSQL 16, SQLAlchemy 2.x (typed ORM), Alembic migrations, psycopg 3 |
| Security | PyJWT (HS256), Argon2id (argon2-cffi), RBAC, rate limiting |
| Cache | Redis 7 (in-memory fallback for tests and single-process development) |
| Testing | Pytest, HTTPX (FastAPI TestClient), pytest-cov |
| Tooling | Ruff (lint and format), mypy, Docker, Docker Compose, GitHub Actions |

Details and reasoning: [TECH_STACK.md](TECH_STACK.md).

## Prerequisites

- **Docker Desktop** (recommended path, works on Windows, macOS and Linux), **or**
- Python 3.12+, PostgreSQL 14+ and (optionally) Redis 7 installed locally.

---

## Quick start with Docker (recommended)

```bash
cd Backend_Projects/01_StockFlow_Python_FastAPI

# 1. Configure environment variables
cp .env.example .env            # Windows PowerShell: Copy-Item .env.example .env
#    edit .env: set POSTGRES_PASSWORD, JWT_SECRET_KEY (and keep DATABASE_URL's password in sync)
#    generate a JWT secret:  python -c "import secrets; print(secrets.token_urlsafe(64))"

# 2. Start PostgreSQL, Redis and the API (migrations run automatically on start)
docker compose up -d --build

# 3. Load development sample data
docker compose exec api python -m scripts.seed

# 4. Run the test suite inside the container
docker compose exec api pytest --cov=app
```

Open **http://localhost:8000/docs**. Click **Authorize** and log in with a demo account (see below).

> Use a database password without `@`, `:` or `/`. It is placed inside a connection URL.

## Local setup without Docker

```bash
# 1. Virtual environment
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1

# 2. Dependencies
pip install -r requirements-dev.txt

# 3. Environment
cp .env.example .env               # then edit DATABASE_URL, TEST_DATABASE_URL, JWT_SECRET_KEY ...
#   No Redis available? set CACHE_BACKEND=memory

# 4. Database (PostgreSQL must be running and the database must exist)
#   createdb stockflow             # or: CREATE DATABASE stockflow;
alembic upgrade head

# 5. Sample data (development only)
python -m scripts.seed

# 6. Run the API
uvicorn app.main:app --reload
```

To start only PostgreSQL and Redis in Docker and run the API locally, use `docker compose up -d db redis`.

## Database migrations

```bash
alembic upgrade head                       # apply all migrations
alembic downgrade -1                       # roll back the last migration
alembic revision --autogenerate -m "msg"   # create a new migration after changing models
alembic current                            # show the applied revision
```

The schema is created **only** by Alembic (`alembic/versions/0001_initial_schema.py`). The application never calls `create_all()`. A test (`test_migrations_match_models`) fails if the models and migrations drift apart.

## Sample data and demo credentials (development only)

`python -m scripts.seed` creates 2 warehouses, 5 categories, 3 suppliers, 18 products, opening stock, sample movements, a transfer and 3 purchase orders (draft, submitted, partially received). It can be run any number of times: existing records are matched by natural key and never duplicated or deleted. It refuses to run when `ENVIRONMENT=production`.

| Role | Email | Password |
|---|---|---|
| Administrator | `admin@stockflow.dev` | value of `SEED_DEMO_PASSWORD` in `.env` |
| Inventory manager | `manager@stockflow.dev` | same |
| Staff (North warehouse) | `staff.north@stockflow.dev` | same |
| Staff (South warehouse) | `staff.south@stockflow.dev` | same |

**Never use these accounts or that password outside local development.**

## Running tests

```bash
pytest                          # all tests (integration tests need PostgreSQL)
pytest tests/unit               # unit tests only, no services needed
pytest --cov=app --cov-report=term-missing
ruff check . && ruff format --check .
mypy app
```

Integration tests use the database in `TEST_DATABASE_URL`. The database name **must end in `_test`**; the suite refuses to run otherwise. The suite creates the database if needed, rebuilds the schema with `alembic upgrade head`, and truncates every table between tests. It never touches your development data.

## API documentation

| URL | What |
|---|---|
| http://localhost:8000/docs | Swagger UI |
| http://localhost:8000/redoc | ReDoc |
| http://localhost:8000/api/v1/openapi.json | OpenAPI schema |
| http://localhost:8000/health | Liveness |
| http://localhost:8000/health/ready | Readiness (database + Redis) |

Full endpoint reference: [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md).

## Example requests

```bash
# Log in
curl -s -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"manager@stockflow.dev","password":"<SEED_DEMO_PASSWORD>"}'
# -> {"access_token":"eyJ...","refresh_token":"...","token_type":"bearer","expires_in":900}

TOKEN=eyJ...   # access_token from the response

# Search products
curl -s "http://localhost:8000/api/v1/products?q=laptop&sort=-selling_price&page_size=5" \
  -H "Authorization: Bearer $TOKEN"

# Stock of one product across warehouses
curl -s http://localhost:8000/api/v1/inventory/products/1 -H "Authorization: Bearer $TOKEN"

# Transfer stock (atomic, safe to retry thanks to the Idempotency-Key)
curl -s -X POST http://localhost:8000/api/v1/inventory/transfers \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "Idempotency-Key: 4b0a7c1e-transfer-001" \
  -d '{"source_warehouse_id":1,"destination_warehouse_id":2,"items":[{"product_id":1,"quantity":3}]}'

# Inventory overview report
curl -s http://localhost:8000/api/v1/reports/overview -H "Authorization: Bearer $TOKEN"
```

## Project structure

```
app/
  main.py                 app factory, middleware, routers
  core/                   config, security, permissions, dependencies, cache, rate limit, errors, logging
  api/v1/endpoints/       auth, users, catalog (products/categories/suppliers), warehouses,
                          inventory, purchase_orders, reports (+ audit logs), health
  models/                 SQLAlchemy models
  schemas/                Pydantic request/response models
  services/               business logic and transactions (inventory, purchase orders, ...)
  repositories/           shared data-access helpers (get-or-404, row locking)
  middleware/             request context (request ID, access log, security headers), body-size limit
  tasks/                  background jobs (low-stock alerts, PO events)
  utils/                  pagination, sorting, search, date ranges
alembic/                  migration environment and versions
scripts/                  seed.py, docker/entrypoint.sh
tests/                    unit/ and integration/ (PostgreSQL)
docs/                     API, database and architecture documentation
```

## Documentation

- [FEATURES.md](FEATURES.md): features and their implementation/verification status
- [TECH_STACK.md](TECH_STACK.md): technologies and why they were chosen
- [ARCHITECTURE.md](ARCHITECTURE.md): layers, modules and request flow
- [docs/DATABASE_DESIGN.md](docs/DATABASE_DESIGN.md): entities, relationships and constraints
- [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md): endpoints, auth and examples
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): concurrency, transactions, caching and idempotency
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): how to deploy (not deployed yet)

## Deployment status

This project has **not been deployed**. [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) describes a realistic deployment process.
