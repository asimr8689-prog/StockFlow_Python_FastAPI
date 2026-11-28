# API Documentation

- **Base URL:** `http://localhost:8000/api/v1`
- **Interactive docs:** Swagger UI at `/docs`, ReDoc at `/redoc`, schema at `/api/v1/openapi.json`
- **Format:** JSON. Money values are strings with two decimals (`"999.00"`). Timestamps are ISO-8601 UTC.

## Authentication

1. `POST /auth/login` with `{"email", "password"}` returns `{access_token, refresh_token, token_type, expires_in}`.
2. Send `Authorization: Bearer <access_token>` on every other request.
3. When the access token expires (15 min by default), call `POST /auth/refresh` with the refresh token. You get a **new pair**; the old refresh token becomes invalid, and re-using it revokes the session.
4. `POST /auth/logout` ends the session immediately.

In Swagger, click **Authorize** and enter your email as *username* plus your password. This uses `POST /auth/token`, an OAuth2 form login.

## Roles

| Permission | admin | inventory_manager | staff |
|---|:-:|:-:|:-:|
| Manage users, roles, warehouse assignments | ✓ | | |
| Create/update/(de)activate warehouses | ✓ | | |
| Manage categories | ✓ | | |
| View products, categories, warehouses, inventory | ✓ | ✓ | ✓ (assigned warehouses only) |
| Stock in / stock out | ✓ | ✓ | ✓ (assigned warehouses only) |
| Manage products, suppliers | ✓ | ✓ | |
| Stock adjustments, transfers | ✓ | ✓ | |
| Create / edit / submit / cancel / receive purchase orders | ✓ | ✓ | |
| Approve / reject purchase orders | ✓ | | |
| Reports | ✓ | ✓ | |
| Audit logs | ✓ | | |

## Conventions

**Pagination.** List endpoints accept `page` (default 1) and `page_size` (default 20, max 100) and return:

```json
{"items": [...], "total": 42, "page": 1, "page_size": 20, "pages": 3}
```

**Sorting.** `sort=name` or `sort=-created_at` (descending). Up to three comma-separated fields. Only whitelisted fields are accepted (`422 invalid_sort` otherwise).

**Search.** `q=` does a case-insensitive substring match. `%` and `_` are matched literally.

**Date filters.** `date_from` and `date_to` (`YYYY-MM-DD`, inclusive, UTC).

**Idempotency.** `POST /inventory/transfers` and `POST /purchase-orders/{id}/receive` accept `Idempotency-Key: <unique string>`. A retry with the same key and body returns the original response with `Idempotent-Replayed: true`. The same key with a different body returns `409`.

**Errors.** Every error uses one envelope:

```json
{
  "error": {
    "code": "insufficient_stock",
    "message": "Insufficient stock for LAP-15-STD in warehouse WH-SOUTH: available 2, requested 5.",
    "details": {"product_id": 2, "warehouse_id": 2, "available": 2, "requested": 5},
    "request_id": "6f1c2e9b0c4d4a5e9f..."
  }
}
```

| Status | `code` examples | When |
|---|---|---|
| 400 | `bad_request`, `invalid_idempotency_key` | malformed request, reversed date range |
| 401 | `not_authenticated` | missing, invalid, expired or revoked token; bad credentials |
| 403 | `forbidden` | role lacks permission, or warehouse not assigned |
| 404 | `not_found` | entity or route does not exist |
| 409 | `conflict`, `insufficient_stock`, `invalid_state_transition` | duplicates, stock, lifecycle |
| 413 | `payload_too_large` | body over `MAX_REQUEST_BODY_BYTES` |
| 422 | `validation_error`, `business_rule_violation`, `invalid_sort` | invalid input or rule violated |
| 429 | `rate_limited` | too many auth attempts (`Retry-After` header) |
| 500 | `internal_error` | unexpected; details only in server logs |

## Endpoints

### Health (no auth)

| Method | Path | Description |
|---|---|---|
| GET | `/health` (also `/api/v1/health`) | Liveness |
| GET | `/health/ready` | Database and Redis checks; 503 if the database is down |

### Auth: `/auth`

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/register` | – | Self-register a **staff** account (only when `ALLOW_PUBLIC_REGISTRATION=true`) |
| POST | `/login` | – | JSON login, rate-limited |
| POST | `/token` | – | OAuth2 form login (Swagger) |
| POST | `/refresh` | – | Rotate refresh token |
| POST | `/logout` | token | Revoke current session |
| POST | `/logout-all` | token | Revoke all sessions |
| GET / PATCH | `/me` | token | View / update own profile |
| POST | `/change-password` | token | Change password; signs out everywhere |

### Users: `/users` (admin)

| Method | Path | Description |
|---|---|---|
| POST | `/users` | Create user with role and warehouses |
| GET | `/users` | List; filters `q`, `role`, `is_active`; sort `email, full_name, role, created_at` |
| GET | `/users/{id}` | Details |
| PATCH | `/users/{id}` | `full_name`, `role`, `is_active` (role change or deactivation revokes tokens) |
| PUT | `/users/{id}/warehouses` | Replace warehouse assignments |

### Categories: `/categories`

| Method | Path | Permission |
|---|---|---|
| GET | `/categories`, `/categories/{id}` | any role |
| POST, PATCH | `/categories`, `/categories/{id}` | admin |
| DELETE | `/categories/{id}` | admin (409 while products use it) |

### Products: `/products`

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/products` | any role | `q`, `category_id`, `supplier_id`, `is_active` (default `true`), sort `name, sku, created_at, cost_price, selling_price, reorder_level` |
| GET | `/products/{id}` | any role | includes supplier links |
| POST | `/products` | manager, admin | unique SKU (stored upper-case) |
| PATCH | `/products/{id}` | manager, admin | partial update; `selling_price >= cost_price` |
| DELETE | `/products/{id}` | manager, admin | archives (soft delete) |
| PUT | `/products/{id}/suppliers` | manager, admin | link supplier / update terms |
| DELETE | `/products/{id}/suppliers/{supplier_id}` | manager, admin | unlink |

### Suppliers: `/suppliers` (manager, admin)

| Method | Path | Notes |
|---|---|---|
| GET / POST | `/suppliers` | filters `q`, `is_active` |
| GET / PATCH / DELETE | `/suppliers/{id}` | DELETE archives |
| GET | `/suppliers/{id}/products` | supplier catalogue |
| GET | `/suppliers/{id}/purchase-orders` | purchase history |

### Warehouses: `/warehouses`

| Method | Path | Permission |
|---|---|---|
| GET | `/warehouses`, `/warehouses/{id}` | any role (staff: assigned only) |
| POST, PATCH | `/warehouses`, `/warehouses/{id}` | admin |
| POST | `/warehouses/{id}/activate`, `/warehouses/{id}/deactivate` | admin (deactivate → 409 while stock > 0) |
| GET | `/warehouses/{id}/summary` | any role (scoped) |
| GET | `/warehouses/{id}/inventory` | any role (scoped); `in_stock_only`, sort `sku, name, quantity` |

### Inventory: `/inventory`

| Method | Path | Permission | Description |
|---|---|---|---|
| GET | `/inventory` | any role (scoped) | Balances; `product_id`, `warehouse_id`, `in_stock_only` |
| GET | `/inventory/products/{id}` | any role (scoped) | Stock of a product per warehouse + total + low-stock flag |
| GET | `/inventory/availability` | any role (scoped) | `product_id`, optional `warehouse_id`, `quantity` |
| GET | `/inventory/low-stock` | any role (scoped) | Products at/below reorder level |
| POST | `/inventory/stock-in` | any role (scoped) | Add stock |
| POST | `/inventory/stock-out` | any role (scoped) | Remove stock (never below 0) |
| POST | `/inventory/adjustments` | manager, admin | Set to counted quantity; reason required |
| POST | `/inventory/transfers` | manager, admin | Atomic multi-line transfer; `Idempotency-Key` |
| GET | `/inventory/transfers`, `/inventory/transfers/{id}` | any role (scoped) | Transfer history |
| GET | `/inventory/movements`, `/inventory/movements/{id}` | any role (scoped) | Ledger; `product_id`, `warehouse_id`, `movement_type`, `performed_by_id`, `date_from`, `date_to` |

### Purchase orders: `/purchase-orders`

| Method | Path | Permission |
|---|---|---|
| GET | `/purchase-orders` (`status`, `supplier_id`, `warehouse_id`, dates), `/purchase-orders/{id}` | manager, admin |
| POST | `/purchase-orders` | manager, admin |
| PATCH | `/purchase-orders/{id}` (draft only) | manager, admin |
| PUT / DELETE | `/purchase-orders/{id}/items`, `/purchase-orders/{id}/items/{item_id}` (draft only) | manager, admin |
| POST | `/purchase-orders/{id}/submit`, `/cancel` | manager, admin |
| POST | `/purchase-orders/{id}/approve`, `/reject` | **admin** |
| POST | `/purchase-orders/{id}/receive` | manager, admin; `Idempotency-Key` |

Lifecycle:

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> submitted: submit
    draft --> cancelled: cancel
    submitted --> approved: approve (admin)
    submitted --> rejected: reject (admin)
    submitted --> cancelled: cancel
    approved --> partially_received: receive (partial)
    approved --> received: receive (all)
    approved --> cancelled: cancel (nothing received)
    partially_received --> partially_received: receive (partial)
    partially_received --> received: receive (rest)
    received --> [*]
    rejected --> [*]
    cancelled --> [*]
```

### Reports: `/reports` (manager, admin)

| Path | Description |
|---|---|
| `/reports/overview` | totals, valuation, low/out-of-stock counts (cached, invalidated on change) |
| `/reports/low-stock`, `/reports/out-of-stock` | optional `warehouse_id`, `limit` |
| `/reports/valuation` | value at cost, total and per warehouse |
| `/reports/warehouses` | per-warehouse summary |
| `/reports/movements/summary` | counts and units in/out per movement type; date, warehouse, product filters |
| `/reports/movements/recent` | latest movements |
| `/reports/purchase-orders` | counts and value per status; date, supplier filters |

### Audit logs: `/audit-logs` (admin)

`GET /audit-logs?actor_id=&action=&entity_type=&entity_id=&date_from=&date_to=`

## Representative examples

### Login

```http
POST /api/v1/auth/login
Content-Type: application/json

{"email": "manager@stockflow.dev", "password": "••••••••••••"}
```

```json
{"access_token": "eyJhbGciOiJIUzI1NiIs...", "refresh_token": "3q2-7w...", "token_type": "bearer", "expires_in": 900}
```

### Create a product

```http
POST /api/v1/products
Authorization: Bearer <token>

{"sku": "kbd-mech-2", "name": "Mechanical Keyboard v2", "category_id": 3,
 "cost_price": "48.00", "selling_price": "84.00", "reorder_level": 15}
```

`201 Created`

```json
{"id": 19, "sku": "KBD-MECH-2", "name": "Mechanical Keyboard v2",
 "category": {"id": 3, "name": "Peripherals"}, "cost_price": "48.00", "selling_price": "84.00",
 "reorder_level": 15, "unit_of_measure": "unit", "is_active": true, "supplier_links": [], "...": "..."}
```

### Stock out with insufficient stock

```http
POST /api/v1/inventory/stock-out
{"product_id": 3, "warehouse_id": 2, "quantity": 5, "reason": "Order #1042"}
```

`409 Conflict` with `code: insufficient_stock` (see the error example above).

### Transfer

```http
POST /api/v1/inventory/transfers
Idempotency-Key: 0d5c7a7e-1b2f-4c0e-9d1e-7f3c2a1b9e44

{"source_warehouse_id": 1, "destination_warehouse_id": 2, "notes": "Weekly rebalance",
 "items": [{"product_id": 16, "quantity": 10}, {"product_id": 18, "quantity": 25}]}
```

`201 Created`

```json
{"id": 2, "source_warehouse": {"id": 1, "code": "WH-NORTH", "name": "North Distribution Centre"},
 "destination_warehouse": {"id": 2, "code": "WH-SOUTH", "name": "South Fulfilment Hub"},
 "items": [{"id": 3, "product": {"id": 16, "sku": "SSD-1TB", "name": "NVMe SSD 1TB"}, "quantity": 10}, "..."],
 "performed_by": {"id": 2, "full_name": "Max Manager", "email": "manager@stockflow.dev"},
 "notes": "Weekly rebalance", "created_at": "2026-11-18T16:30:12.481Z"}
```

### Receive a delivery

```http
POST /api/v1/purchase-orders/3/receive
{"reference": "GRN-2026-0042", "items": [{"item_id": 5, "quantity": 4}]}
```

`201 Created`. The response is the full order with `status: "partially_received"` or `"received"`, updated `quantity_received`/`quantity_outstanding`, and the new receipt. Re-posting the same `reference` returns `409`.
