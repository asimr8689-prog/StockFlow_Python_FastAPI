# Architecture Deep Dive

The high-level overview (layers, modules, request flow) is in the root [ARCHITECTURE.md](../ARCHITECTURE.md). This document explains the mechanisms that protect inventory correctness and security.

## 1. Inventory consistency

### The ledger model

- `inventory_balances` holds **one row per (product, warehouse)** with the current on-hand quantity (`UNIQUE(product_id, warehouse_id)`, `CHECK (quantity >= 0)`).
- `inventory_movements` is an append-only ledger. Every change to a balance writes one row with `quantity_delta` (signed, never 0), `balance_after`, `movement_type`, `reason`, `reference_type/reference_id` (transfer or PO receipt) and `performed_by_id`.
- The only code path that changes a balance is `InventoryService.apply_movement()`. It updates the balance and writes the ledger row in the same transaction. Stock cannot change without a ledger record.

### Locking

`_lock_balance(product, warehouse)`:

1. `INSERT … ON CONFLICT DO NOTHING` creates the row if it does not exist, without racing another request doing the same.
2. `SELECT … FOR UPDATE` (with `populate_existing`, so a stale in-memory copy is never used) locks the row until commit or rollback.

Two concurrent withdrawals on the same location are therefore serialised by PostgreSQL. The second one reads the quantity the first one left, and fails cleanly with `409 insufficient_stock` if there is not enough. `test_concurrency.py` fires 12 simultaneous withdrawals of 1 unit against a stock of 5 and expects exactly 5 successes.

### Deadlock avoidance

A transfer or receipt touches several rows. All of them are locked **up front in a deterministic order** (sorted by `(product_id, warehouse_id)`) before any quantity changes. Opposite transfers A→B and B→A therefore acquire locks in the same order and cannot deadlock (`test_opposite_transfers_do_not_deadlock`).

### Atomicity

Services never commit. The endpoint commits once after the whole operation, including audit and idempotency records, has succeeded. If line 2 of a transfer fails, line 1's changes are rolled back with everything else (`test_failed_transfer_rolls_back_every_line`).

### Defence in depth

| Rule | Application | Database |
|---|---|---|
| No negative stock | check in `apply_movement` | `CHECK (quantity >= 0)`, `CHECK (balance_after >= 0)` |
| Movement must change something | check | `CHECK (quantity_delta <> 0)` |
| Transfer endpoints differ | Pydantic + service | `CHECK (source <> destination)` |
| Cannot receive more than ordered | service | `CHECK (quantity_received <= quantity_ordered)` |
| Unique SKU / email / codes | pre-check (friendly 409) | `UNIQUE` (safety net → generic 409) |

## 2. Purchase-order receipts and duplicate protection

Receiving goods is where duplicates do real damage, because each duplicate would add stock that never arrived. Three layers prevent it:

1. **Row lock on the purchase order** (`SELECT … FOR UPDATE`) for the whole receipt, so two receipts for one order run one after the other.
2. **Unique receipt reference** per order (`UNIQUE(purchase_order_id, reference)`, e.g. the supplier's delivery-note number). Booking the same delivery twice returns `409`.
3. **Idempotency-Key** header (optional) for safe client retries after a timeout.

Received goods go through `apply_movement()` with type `purchase_receipt`, so they appear in the same ledger as every other movement.

## 3. Idempotency keys

`IdempotencyService` stores `(user_id, key)` with a hash of the request body, **inside the same transaction** as the operation:

| Situation | Behaviour |
|---|---|
| First request | key inserted → operation runs → response stored → single commit |
| Retry after success | stored status and body are replayed, header `Idempotent-Replayed: true` |
| Same key, different body | `409` |
| Concurrent duplicate | the second `INSERT` waits on the unique index until the first commits, then replays |
| First request failed | its key was rolled back, so the retry executes normally |

## 4. Authentication and session design

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant DB as PostgreSQL
    C->>A: POST /auth/login
    A->>DB: create auth_session (sid) + refresh token hash
    A-->>C: access JWT (sub, sid, role, ver, exp 15m) + refresh token
    C->>A: GET /... Bearer JWT
    A->>DB: user active? token_version == ver? session not revoked?
    C->>A: POST /auth/refresh (token R1)
    A->>DB: lock R1, mark used, issue R2 in same session
    C->>A: POST /auth/refresh (R1 again: stolen copy)
    A->>DB: reuse detected -> revoke session (all tokens die)
```

- **Logout** revokes the session row. Every access token carrying that `sid` is rejected immediately, without waiting for expiry.
- **Password change, role change, deactivation** increment `users.token_version` and revoke all sessions.
- **Login timing:** unknown e-mail addresses still run an Argon2 verification against a dummy hash, so response time does not reveal which accounts exist. The error message is identical in both cases.
- **Rate limiting:** fixed-window counters in Redis keyed by client IP and endpoint (login, token, refresh, register, change-password).

## 5. Caching

| Cached | Key namespace(s) | Invalidated when |
|---|---|---|
| Product list pages, product details | `catalog` | any product/category/supplier-link change |
| Category list pages | `catalog` | any category change |
| Report overview | `catalog` + `inventory` | catalog change or any stock movement |

- **Namespace versioning:** keys embed a version counter (`stockflow:catalog7:...`). Invalidation is a single `INCR` of the version, with no key scans. Old keys expire through their TTL.
- **After-commit only:** bumps are registered with `run_after_commit()`, so they happen only when the change is durable.
- **Live stock is never cached.** Balances, availability, movements and every write path read PostgreSQL directly under locks.
- **Failure mode:** Redis errors are logged and treated as cache misses. Readiness reports `degraded`, not `unavailable`.

## 6. Background work

`BackgroundTasks` run after the response is sent:

- `check_low_stock(product_ids)` runs after any stock decrease. It aggregates totals in SQL and emits `low_stock_alert` for products at or below their reorder level, with a per-product cooldown stored in the cache.
- `publish_purchase_order_event` runs on submit, approve, reject, cancel and receive.

Both go through the `Notifier` protocol. The default `LogNotifier` writes structured log events, and tests swap in a recording notifier.

## 7. Observability

- JSON logs (`LOG_JSON=true`) with `timestamp, level, logger, message, request_id, user_id` plus event fields.
- One `request_completed` line per request: method, path, status, duration, client IP.
- `X-Request-ID` is accepted from the client (validated) or generated, echoed in the response header, included in error bodies, and stored on audit rows. This lets you trace a support ticket from the response to the logs to the audit trail.
