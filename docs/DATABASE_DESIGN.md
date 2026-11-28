# Database Design

PostgreSQL 16 · SQLAlchemy 2.x models in `app/models` · schema created by Alembic (`alembic/versions/0001_initial_schema.py`).

All constraint and index names follow a naming convention (`pk_`, `fk_`, `uq_`, `ck_`, `ix_`) so migrations are deterministic.

## Entity–relationship diagram

```mermaid
erDiagram
    users ||--o{ user_warehouses : "assigned to"
    warehouses ||--o{ user_warehouses : "has staff"
    users ||--o{ auth_sessions : "logs in"
    auth_sessions ||--o{ refresh_tokens : "rotates"

    categories |o--o{ products : "classifies"
    products ||--o{ product_suppliers : "supplied by"
    suppliers ||--o{ product_suppliers : "supplies"

    products ||--o{ inventory_balances : "stocked as"
    warehouses ||--o{ inventory_balances : "holds"
    products ||--o{ inventory_movements : "moved"
    warehouses ||--o{ inventory_movements : "at"
    users ||--o{ inventory_movements : "performed by"

    warehouses ||--o{ stock_transfers : "source / destination"
    stock_transfers ||--|{ stock_transfer_items : "contains"
    products ||--o{ stock_transfer_items : "moved"

    suppliers ||--o{ purchase_orders : "receives"
    warehouses ||--o{ purchase_orders : "delivers to"
    users ||--o{ purchase_orders : "created / decided by"
    purchase_orders ||--o{ purchase_order_items : "lines"
    products ||--o{ purchase_order_items : "ordered"
    purchase_orders ||--o{ purchase_order_receipts : "deliveries"
    purchase_order_receipts ||--|{ purchase_order_receipt_items : "lines"
    purchase_order_items ||--o{ purchase_order_receipt_items : "received"

    users |o--o{ audit_logs : "actor"
    users ||--o{ idempotency_keys : "owns"

    products {
        int id PK
        varchar sku UK
        varchar name
        int category_id FK
        numeric cost_price "CHECK >= 0"
        numeric selling_price "CHECK >= 0"
        int reorder_level "CHECK >= 0"
        bool is_active
    }
    inventory_balances {
        int id PK
        int product_id FK
        int warehouse_id FK
        int quantity "CHECK >= 0"
    }
    inventory_movements {
        int id PK
        int product_id FK
        int warehouse_id FK
        varchar movement_type
        int quantity_delta "CHECK <> 0"
        int balance_after "CHECK >= 0"
        int performed_by_id FK
        timestamptz created_at
    }
    purchase_order_items {
        int id PK
        int purchase_order_id FK
        int product_id FK
        int quantity_ordered "CHECK > 0"
        int quantity_received "CHECK <= ordered"
        numeric unit_cost
    }
```

## Tables

### Identity and access

| Table | Purpose | Key constraints |
|---|---|---|
| `users` | Accounts. `role` ∈ {admin, inventory_manager, staff}; `token_version` invalidates old tokens. | `uq_users_email`, `ck_users_role_valid`, `ix_users_role` |
| `user_warehouses` | Staff ↔ warehouse assignment (many-to-many). | composite PK, FKs `ON DELETE CASCADE` |
| `auth_sessions` | One row per login; access tokens carry its UUID (`sid`). `revoked_at` = logged out. | FK users cascade, `ix_auth_sessions_user_id` |
| `refresh_tokens` | Rotating refresh tokens, **SHA-256 hash only**, `used_at` marks rotation. | `uq_refresh_tokens_token_hash` |

### Catalog

| Table | Purpose | Key constraints |
|---|---|---|
| `categories` | Product categories. | `uq_categories_name` (+ case-insensitive check in service) |
| `suppliers` | Supplier master data; archived via `is_active`. | `uq_suppliers_code`, `ix_suppliers_name` |
| `products` | Products; archived via `is_active` (never physically deleted because the ledger references them). | `uq_products_sku`, price/reorder `CHECK`s, `ix_products_name`, `ix_products_category_id`, `ix_products_is_active`, FK category `RESTRICT` |
| `product_suppliers` | Which suppliers supply which product (supplier SKU, unit cost, lead time, preferred). | composite PK, non-negative `CHECK`s |

### Warehouses and inventory

| Table | Purpose | Key constraints |
|---|---|---|
| `warehouses` | Physical locations. | `uq_warehouses_code` |
| `inventory_balances` | Current quantity per (product, warehouse). The **only** stored stock figure; totals are computed with `SUM`, never duplicated. | `uq_inventory_balances_product_warehouse`, `ck_inventory_balances_quantity_non_negative`, FKs `RESTRICT` |
| `inventory_movements` | Immutable ledger of every change: type, signed delta, resulting balance, reason, reference, user, time. | type/delta/balance `CHECK`s; indexes on `(product_id, created_at)`, `(warehouse_id, created_at)`, `(reference_type, reference_id)`, `movement_type`, `performed_by_id`, `created_at` |
| `stock_transfers` | Header of a warehouse-to-warehouse transfer. | `ck_stock_transfers_distinct_warehouses` |
| `stock_transfer_items` | Transfer lines. | `uq_stock_transfer_items_transfer_product`, `quantity > 0` |

### Purchasing

| Table | Purpose | Key constraints |
|---|---|---|
| `purchase_orders` | Order header + lifecycle status and timestamps (submitted, decided, cancelled, received). `po_number` = `PO-000123`. | `uq_purchase_orders_po_number`, `ck_purchase_orders_status_valid`, indexes on supplier, warehouse, status |
| `purchase_order_items` | Ordered lines with received quantity. | `uq_purchase_order_items_order_product`, `quantity_ordered > 0`, `0 <= quantity_received <= quantity_ordered` |
| `purchase_order_receipts` | One row per delivery. | `uq_purchase_order_receipts_order_reference` (no double booking) |
| `purchase_order_receipt_items` | Quantities received per line in a delivery. | `quantity > 0` |

### Audit and platform

| Table | Purpose | Key constraints |
|---|---|---|
| `audit_logs` | Actor, action, entity type/id, JSONB change set, IP, request ID. Actor FK `SET NULL` so history survives. | indexes on actor, action, created_at, (entity_type, entity_id) |
| `idempotency_keys` | Stored responses for retried POSTs. | `uq_idempotency_keys_user_key` |

## Important design decisions

1. **Single source of truth for stock.** Quantities live only in `inventory_balances`. Product totals, warehouse totals and valuation are aggregated on demand in SQL.
2. **Ledger + balance.** The balance gives O(1) reads and a lockable row; the ledger gives full traceability. `balance_after` on each movement allows reconciliation (`SUM(quantity_delta)` per location equals the balance whenever all stock entered through the API).
3. **Soft delete for referenced master data.** Products and suppliers are archived, never deleted, because movements and purchase orders reference them (`ON DELETE RESTRICT`). Categories can be deleted only when unused.
4. **Enums as `VARCHAR(32)` + `CHECK`.** This is easier to evolve with migrations than PostgreSQL `ENUM` types, while the database still rejects invalid values.
5. **Money as `NUMERIC(12,2)`**, never floating point. It is exposed in JSON as a string (`"999.00"`) to avoid precision loss in clients.
6. **Timestamps** are `TIMESTAMP WITH TIME ZONE`, set by the database (`now()`), stored in UTC.
7. **Transactions.** Every write request is one transaction. Stock-changing operations take row locks (`FOR UPDATE`) in a deterministic order. See [ARCHITECTURE.md](ARCHITECTURE.md).

## Applying the schema

```bash
alembic upgrade head        # create / upgrade
alembic downgrade base      # drop everything (development only!)
```
