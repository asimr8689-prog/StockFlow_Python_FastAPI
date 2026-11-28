# Features and Status

**Status legend**

- **Implemented**: code complete, covered by automated tests that are written but **not yet executed** (see the verification note).
- **Implemented (no dedicated test)**: code complete, no specific automated test.
- **Not implemented**: deliberately left out; reason given.

> **Verification note (2026-11-18).** All code was written and checked with `ruff check`, `ruff format --check` and `python -m compileall`. The 171 test cases and `mypy` have **not been executed yet**, because the build environment could not install FastAPI, SQLAlchemy and the other dependencies. Until `pytest` has been run and passes, treat every "Implemented" item as *implemented, verification pending*. Run `docker compose exec api pytest --cov=app` to verify.

## Authentication and user management

| Feature | Status | Tests |
|---|---|---|
| Registration (restricted: disabled by default, always creates `staff`, cannot pick role) | Implemented | `test_auth.py` |
| Login (JSON) + OAuth2 form login for Swagger | Implemented | `test_auth.py` |
| Argon2id password hashing, automatic rehash | Implemented | `test_security.py` |
| Short-lived JWT access tokens (issuer, type, expiry and required-claim checks) | Implemented | `test_security.py`, `test_auth.py` |
| Rotating refresh tokens, hashed at rest, reuse detection | Implemented | `test_auth.py` |
| Logout (session revoked, access token dies immediately) and logout-all | Implemented | `test_auth.py` |
| Password change (invalidates all sessions and tokens) | Implemented | `test_auth.py` |
| Profile (`GET`/`PATCH /auth/me`) | Implemented | `test_auth.py` |
| Admin user management, role assignment, activate/deactivate | Implemented | `test_rbac_and_users.py` |
| Role change or deactivation revokes existing tokens | Implemented | `test_rbac_and_users.py` |
| Admin cannot demote or deactivate self; last admin protected | Implemented | `test_rbac_and_users.py` |
| Warehouse assignment for staff | Implemented | `test_rbac_and_users.py` |

## Authorization (RBAC)

| Feature | Status | Tests |
|---|---|---|
| Permission matrix for admin / inventory_manager / staff | Implemented | `test_permissions.py` |
| Enforced on every endpoint via `require_permission` | Implemented | `test_rbac_and_users.py` |
| Staff limited to assigned warehouses (lists, stock, movements, transfers) | Implemented | `test_rbac_and_users.py`, `test_inventory.py` |

## Catalog

| Feature | Status | Tests |
|---|---|---|
| Product CRUD, unique SKU (normalised upper-case), archive instead of delete | Implemented | `test_catalog.py` |
| Cost/selling price (selling ≥ cost), reorder level, optional image URL, unit of measure | Implemented | `test_catalog.py`, `test_schemas.py` |
| Search (name/SKU, LIKE wildcards escaped), filters, pagination, whitelisted sorting | Implemented | `test_catalog.py` |
| Categories CRUD, case-insensitive unique name, delete only when unused | Implemented | `test_catalog.py` |
| Suppliers CRUD, archive, contact info, unique code | Implemented | `test_catalog.py` |
| Supplier ↔ product links (supplier SKU, unit cost, lead time, preferred) | Implemented | `test_catalog.py` |
| Supplier purchase history | Implemented | `test_purchase_orders.py` |

## Warehouses

| Feature | Status | Tests |
|---|---|---|
| Create / update / view / list | Implemented | `test_platform.py` |
| Activate / deactivate (blocked while holding stock) | Implemented | `test_platform.py` |
| Warehouse inventory overview and summary | Implemented | `test_reports.py` |

## Inventory (core module)

| Feature | Status | Tests |
|---|---|---|
| Stock in / stock out | Implemented | `test_inventory.py` |
| Counted adjustment (reason required, audited) | Implemented | `test_inventory.py` |
| Multi-line transfers between warehouses, atomic | Implemented | `test_inventory.py` |
| Rollback of the whole transfer if any line fails | Implemented | `test_inventory.py` |
| No negative stock (code check + DB `CHECK`) | Implemented | `test_inventory.py` |
| Row locking against races / overselling | Implemented | `test_concurrency.py` |
| Deadlock-free opposite transfers (sorted lock order) | Implemented | `test_concurrency.py` |
| Movement ledger: type, quantity, balance after, reason, user, timestamp, reference | Implemented | `test_inventory.py` |
| Stock by product, by warehouse, availability check | Implemented | `test_inventory.py`, `test_reports.py` |
| Low-stock detection and background alert | Implemented | `test_inventory.py` |
| Archived products / inactive warehouses cannot move stock | Implemented | `test_inventory.py` |
| Idempotency-Key on transfers | Implemented | `test_inventory.py` |

## Purchase orders

| Feature | Status | Tests |
|---|---|---|
| Create with lines, auto PO number | Implemented | `test_purchase_orders.py` |
| Edit drafts, add/update/remove lines | Implemented | `test_purchase_orders.py` |
| Submit → approve / reject (admin) → receive; cancel | Implemented | `test_purchase_orders.py`, `test_po_state_machine.py` |
| Invalid lifecycle transitions rejected (409) | Implemented | `test_purchase_orders.py`, `test_po_state_machine.py` |
| Partial receipts, over-receipt rejected | Implemented | `test_purchase_orders.py` |
| Duplicate receipt prevention (unique reference + row lock + Idempotency-Key) | Implemented | `test_purchase_orders.py` |
| Receipts booked through the inventory ledger | Implemented | `test_purchase_orders.py` |
| PO lifecycle notification events (background) | Implemented (no dedicated test) | – |

## Reports

| Feature | Status | Tests |
|---|---|---|
| Totals: products, warehouses, suppliers, quantity, valuation, low/out-of-stock counts | Implemented | `test_reports.py` |
| Low-stock and out-of-stock lists (optionally per warehouse) | Implemented | `test_reports.py` |
| Stock valuation at cost (total and per warehouse) | Implemented | `test_reports.py` |
| Warehouse summaries | Implemented | `test_reports.py` |
| Movement summary and PO summary with date filters | Implemented | `test_reports.py` |
| Recent movements | Implemented | `test_reports.py` |
| All aggregation done in SQL | Implemented | design (see `report_service.py`) |

## Audit logging

| Feature | Status | Tests |
|---|---|---|
| Users, roles, products, categories, suppliers, warehouses, adjustments, transfers, PO state changes | Implemented | `test_catalog.py`, `test_inventory.py`, `test_purchase_orders.py`, `test_platform.py` |
| Actor, action, entity, diff, IP, request ID; secrets stripped | Implemented | `test_cache_and_utils.py`, `test_catalog.py` |
| Admin-only, filterable audit-log API | Implemented | `test_platform.py`, `test_rbac_and_users.py` |

## Platform and security

| Feature | Status | Tests |
|---|---|---|
| Versioned API `/api/v1`, Swagger `/docs`, ReDoc `/redoc` | Implemented | `test_platform.py` |
| Consistent error envelope, no internals or input echoed in errors | Implemented | `test_platform.py`, `test_auth.py` |
| Redis caching (catalog lists/details, categories, overview report) with versioned invalidation | Implemented | `test_catalog.py`, `test_reports.py`, `test_cache_and_utils.py` |
| Rate limiting on auth endpoints | Implemented | `test_auth.py` |
| Health (liveness) and readiness (DB + Redis) | Implemented | `test_platform.py` |
| Structured JSON logging with request ID / user ID | Implemented (no dedicated test) | – |
| Request ID propagation, security headers | Implemented | `test_platform.py` |
| Request body size limit (413) | Implemented | `test_platform.py` |
| CORS from environment settings | Implemented | `test_platform.py` |
| Alembic migration matches models | Implemented | `test_platform.py` |
| Idempotent development seed script | Implemented | `test_platform.py`, CI step |
| Docker image, Docker Compose stack, GitHub Actions CI | Implemented (not executed) | – |

## Not implemented (deliberately)

| Item | Reason |
|---|---|
| Background **report generation / export** (e.g. CSV files) | Reports are fast SQL aggregates returned synchronously. Async export needs file storage, which is out of scope for this project. |
| Real e-mail / Slack delivery of notifications | Alerts are emitted as structured log events through a `Notifier` interface; a real channel can be plugged in later. |
| Durable job queue (Celery/RQ) | Not justified for the current non-critical, re-derivable background work (see TECH_STACK.md). |
| Frontend dashboard | Out of scope by design; Swagger/ReDoc are the interface. |
| Production deployment | Not deployed. See docs/DEPLOYMENT.md. |
