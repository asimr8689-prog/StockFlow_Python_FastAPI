# Architecture

StockFlow is a layered, modular monolith. Each layer has one job and only depends on the layers below it.

```mermaid
flowchart TD
    Client[Client: Swagger / SPA / mobile] -->|HTTPS JSON| MW

    subgraph API[FastAPI application]
      MW[Middleware<br/>request ID · access log · security headers · body-size limit · CORS]
      EP[Endpoints app/api/v1/endpoints<br/>validation · status codes · commit]
      DEP[Dependencies app/core/dependencies<br/>DB session · JWT auth · require_permission · rate limit]
      SV[Services app/services<br/>business rules · locking · audit]
      RP[Repositories / models<br/>SQLAlchemy 2.x]
      BG[Background tasks app/tasks<br/>low-stock alerts · PO events]
    end

    MW --> EP
    EP --> DEP
    EP --> SV
    SV --> RP
    EP -. after response .-> BG
    RP --> PG[(PostgreSQL)]
    SV -. cache invalidation after commit .-> RD[(Redis)]
    EP -. cached reads .-> RD
    DEP -. rate-limit counters .-> RD
```

## Layers

| Layer | Location | Responsibility |
|---|---|---|
| Middleware | `app/middleware` | Pure ASGI. Assigns/propagates `X-Request-ID`, writes one structured access-log line per request, adds security headers, rejects oversized bodies (413). |
| Endpoints | `app/api/v1/endpoints` | HTTP only: parse and validate input (Pydantic), call a service, **commit the unit of work**, map to a response schema, schedule background tasks. |
| Dependencies | `app/core/dependencies.py`, `rate_limit.py` | DB session per request, JWT validation (signature, expiry, session not revoked, token version), permission checks, rate limiting. |
| Services | `app/services` | All business rules: stock never negative, row locking, transfers, PO state machine, idempotency, audit records. Services **never commit**. |
| Repositories | `app/repositories` | Shared data-access helpers (`get_or_404`, `get_for_update_or_404`); list queries are built in services as composable `select()` statements. |
| Models | `app/models` | SQLAlchemy 2 typed models, constraints, indexes. |
| Schemas | `app/schemas` | Pydantic request/response contracts. Request models reject unknown fields. |
| Core | `app/core` | Settings, security primitives, RBAC matrix, cache, error handlers, logging. |
| Tasks | `app/tasks` | Background jobs behind a `Notifier` interface. |

## Modules

| Module | Endpoints | Service |
|---|---|---|
| Auth | `/auth/*` | `auth_service.py` |
| Users | `/users/*` | `user_service.py` |
| Catalog | `/products`, `/categories`, `/suppliers` | `catalog_service.py` |
| Warehouses | `/warehouses/*` | `warehouse_service.py` |
| Inventory | `/inventory/*` (balances, stock-in/out, adjustments, transfers, movements) | `inventory_service.py` |
| Purchase orders | `/purchase-orders/*` | `purchase_order_service.py` |
| Reports | `/reports/*` | `report_service.py` |
| Audit | `/audit-logs` | `audit_service.py` |
| Health | `/health`, `/health/ready` | – |

## Request flow: a stock transfer

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant M as Middleware
    participant E as Endpoint
    participant D as Dependencies
    participant I as IdempotencyService
    participant S as InventoryService
    participant DB as PostgreSQL
    participant R as Redis

    C->>M: POST /api/v1/inventory/transfers (Bearer, Idempotency-Key)
    M->>E: request (request ID assigned)
    E->>D: get_db, authenticate, require INVENTORY_TRANSFER
    D->>DB: load user + session (active? not revoked? token_version?)
    E->>I: start(key, payload hash)
    I->>DB: INSERT idempotency key ON CONFLICT DO NOTHING
    alt key already completed
        I-->>C: stored response (Idempotent-Replayed: true)
    end
    E->>S: transfer(user, data)
    S->>DB: validate warehouses/products
    S->>DB: lock all balance rows in sorted order (FOR UPDATE)
    loop each line
        S->>DB: source -= qty (fails -> InsufficientStockError)
        S->>DB: destination += qty, two ledger rows
    end
    S->>DB: audit_logs row
    E->>I: finish(201, body)
    E->>DB: COMMIT (all or nothing)
    DB-->>R: after_commit hook bumps "inventory" cache namespace
    E-->>C: 201 TransferRead
    E-)E: background: low-stock check -> Notifier
```

If any step raises, the endpoint does not commit. The session is rolled back and **nothing** is persisted: no balance change, no ledger row, no transfer record, no idempotency key. The client then gets an error envelope with the request ID.

## Cross-cutting decisions

- **Unit of work at the request boundary.** Services only `flush()`. The endpoint commits once, so a business change, its ledger entries, its audit row and its idempotency record always commit together.
- **After-commit hooks.** Cache invalidation is registered with `run_after_commit()` and only runs if the transaction commits (SQLAlchemy `after_commit` event), so a rolled-back request never invalidates or pollutes the cache.
- **Errors.** Domain exceptions (`NotFoundError`, `ConflictError`, `InsufficientStockError`, `InvalidStateTransitionError`, ...) map to one JSON envelope. Unexpected exceptions are logged with a stack trace and returned as a generic 500. Validation errors never echo input values.
- **Security by default.** All routers except `/auth/login|token|refresh|register` and health require a valid token, and every route declares a permission. Staff are additionally scoped to their warehouses inside the services.

Deeper detail on concurrency, caching, idempotency and token handling: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
