from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    AuditLog,
    InventoryMovement,
    Product,
    StockTransfer,
    Warehouse,
)
from app.tasks import notifications
from tests import factories

API = "/api/v1"


class RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def send(self, event: str, payload: dict[str, Any]) -> None:
        self.events.append((event, payload))


@pytest.fixture
def notifier() -> Any:
    recorder = RecordingNotifier()
    previous = notifications.get_notifier()
    notifications.set_notifier(recorder)
    yield recorder
    notifications.set_notifier(previous)


@pytest.fixture
def product(db: Session) -> Product:
    return factories.create_product(db, "WID-1", reorder_level=5)


def _movement_count(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(InventoryMovement)) or 0)


# --- stock in / out -----------------------------------------------------------------------


def test_stock_in_creates_balance_and_movement(
    client: TestClient,
    db: Session,
    staff: Any,
    staff_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
) -> None:
    response = client.post(
        f"{API}/inventory/stock-in",
        headers=staff_headers,
        json={
            "product_id": product.id,
            "warehouse_id": warehouse_a.id,
            "quantity": 20,
            "reason": "Initial count",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["balance"]["quantity"] == 20
    movement = body["movement"]
    assert movement["movement_type"] == "stock_in"
    assert movement["quantity_delta"] == 20
    assert movement["balance_after"] == 20
    assert movement["performed_by"]["id"] == staff.id
    assert movement["reason"] == "Initial count"
    assert factories.stock_of(db, product.id, warehouse_a.id) == 20


def test_stock_out_reduces_balance(
    client: TestClient,
    db: Session,
    staff_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
) -> None:
    factories.set_stock(db, product, warehouse_a, 10)
    response = client.post(
        f"{API}/inventory/stock-out",
        headers=staff_headers,
        json={"product_id": product.id, "warehouse_id": warehouse_a.id, "quantity": 4},
    )
    assert response.status_code == 201
    assert response.json()["movement"]["quantity_delta"] == -4
    assert factories.stock_of(db, product.id, warehouse_a.id) == 6


def test_negative_stock_is_prevented(
    client: TestClient,
    db: Session,
    staff_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
) -> None:
    factories.set_stock(db, product, warehouse_a, 3)
    response = client.post(
        f"{API}/inventory/stock-out",
        headers=staff_headers,
        json={"product_id": product.id, "warehouse_id": warehouse_a.id, "quantity": 4},
    )
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "insufficient_stock"
    assert error["details"] == {
        "product_id": product.id,
        "warehouse_id": warehouse_a.id,
        "available": 3,
        "requested": 4,
    }
    assert factories.stock_of(db, product.id, warehouse_a.id) == 3
    assert _movement_count(db) == 0


def test_stock_out_from_empty_location_is_prevented(
    client: TestClient,
    db: Session,
    staff_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
) -> None:
    response = client.post(
        f"{API}/inventory/stock-out",
        headers=staff_headers,
        json={"product_id": product.id, "warehouse_id": warehouse_a.id, "quantity": 1},
    )
    assert response.status_code == 409


def test_quantity_must_be_positive(
    client: TestClient, staff_headers: dict[str, str], product: Product, warehouse_a: Warehouse
) -> None:
    for quantity in (0, -5):
        response = client.post(
            f"{API}/inventory/stock-in",
            headers=staff_headers,
            json={"product_id": product.id, "warehouse_id": warehouse_a.id, "quantity": quantity},
        )
        assert response.status_code == 422


def test_unknown_product_or_warehouse_is_404(
    client: TestClient, manager_headers: dict[str, str], product: Product, warehouse_a: Warehouse
) -> None:
    missing_product = client.post(
        f"{API}/inventory/stock-in",
        headers=manager_headers,
        json={"product_id": 999, "warehouse_id": warehouse_a.id, "quantity": 1},
    )
    assert missing_product.status_code == 404
    missing_warehouse = client.post(
        f"{API}/inventory/stock-in",
        headers=manager_headers,
        json={"product_id": product.id, "warehouse_id": 999, "quantity": 1},
    )
    assert missing_warehouse.status_code == 404


def test_archived_product_and_inactive_warehouse_cannot_move(
    client: TestClient, db: Session, manager_headers: dict[str, str], warehouse_a: Warehouse
) -> None:
    archived = factories.create_product(db, "OLD-1", is_active=False)
    closed = factories.create_warehouse(db, "WH-X", "Closed", is_active=False)
    active = factories.create_product(db, "NEW-1")
    r1 = client.post(
        f"{API}/inventory/stock-in",
        headers=manager_headers,
        json={"product_id": archived.id, "warehouse_id": warehouse_a.id, "quantity": 1},
    )
    r2 = client.post(
        f"{API}/inventory/stock-in",
        headers=manager_headers,
        json={"product_id": active.id, "warehouse_id": closed.id, "quantity": 1},
    )
    assert r1.status_code == 422
    assert r2.status_code == 422


# --- adjustments --------------------------------------------------------------------------


def test_adjustment_sets_counted_quantity_and_is_audited(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
) -> None:
    factories.set_stock(db, product, warehouse_a, 10)
    response = client.post(
        f"{API}/inventory/adjustments",
        headers=manager_headers,
        json={
            "product_id": product.id,
            "warehouse_id": warehouse_a.id,
            "counted_quantity": 7,
            "reason": "Cycle count: 3 damaged units",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["movement"]["quantity_delta"] == -3
    assert response.json()["movement"]["movement_type"] == "adjustment"
    assert factories.stock_of(db, product.id, warehouse_a.id) == 7
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "inventory.adjusted")).one()
    assert audit.changes is not None
    assert audit.changes["quantity"] == {"from": 10, "to": 7}


def test_adjustment_requires_reason_and_a_change(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
) -> None:
    factories.set_stock(db, product, warehouse_a, 10)
    no_reason = client.post(
        f"{API}/inventory/adjustments",
        headers=manager_headers,
        json={"product_id": product.id, "warehouse_id": warehouse_a.id, "counted_quantity": 7},
    )
    assert no_reason.status_code == 422
    no_change = client.post(
        f"{API}/inventory/adjustments",
        headers=manager_headers,
        json={
            "product_id": product.id,
            "warehouse_id": warehouse_a.id,
            "counted_quantity": 10,
            "reason": "recount",
        },
    )
    assert no_change.status_code == 422


# --- transfers ----------------------------------------------------------------------------


def _transfer(
    client: TestClient,
    headers: dict[str, str],
    source: Warehouse,
    destination: Warehouse,
    items: list[dict[str, int]],
    key: str | None = None,
) -> Any:
    extra = {"Idempotency-Key": key} if key else {}
    return client.post(
        f"{API}/inventory/transfers",
        headers={**headers, **extra},
        json={
            "source_warehouse_id": source.id,
            "destination_warehouse_id": destination.id,
            "items": items,
            "notes": "Rebalance",
        },
    )


def test_transfer_moves_stock_atomically(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    factories.set_stock(db, product, warehouse_a, 10)
    response = _transfer(
        client,
        manager_headers,
        warehouse_a,
        warehouse_b,
        [{"product_id": product.id, "quantity": 4}],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source_warehouse"]["code"] == "WH-A"
    assert body["items"][0]["quantity"] == 4
    assert factories.stock_of(db, product.id, warehouse_a.id) == 6
    assert factories.stock_of(db, product.id, warehouse_b.id) == 4

    movements = db.scalars(
        select(InventoryMovement).where(InventoryMovement.reference_id == body["id"])
    ).all()
    assert sorted((m.movement_type.value, m.quantity_delta) for m in movements) == [
        ("transfer_in", 4),
        ("transfer_out", -4),
    ]


def test_failed_transfer_rolls_back_every_line(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    plenty = factories.create_product(db, "PLENTY")
    scarce = factories.create_product(db, "SCARCE")
    factories.set_stock(db, plenty, warehouse_a, 50)
    factories.set_stock(db, scarce, warehouse_a, 2)

    response = _transfer(
        client,
        manager_headers,
        warehouse_a,
        warehouse_b,
        [{"product_id": plenty.id, "quantity": 10}, {"product_id": scarce.id, "quantity": 5}],
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "insufficient_stock"
    # The first line had already been applied inside the transaction - it must be undone.
    assert factories.stock_of(db, plenty.id, warehouse_a.id) == 50
    assert factories.stock_of(db, plenty.id, warehouse_b.id) == 0
    assert factories.stock_of(db, scarce.id, warehouse_a.id) == 2
    assert _movement_count(db) == 0
    assert db.scalar(select(func.count()).select_from(StockTransfer)) == 0


def test_transfer_to_same_or_inactive_warehouse_is_rejected(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
) -> None:
    factories.set_stock(db, product, warehouse_a, 5)
    same = _transfer(
        client,
        manager_headers,
        warehouse_a,
        warehouse_a,
        [{"product_id": product.id, "quantity": 1}],
    )
    assert same.status_code == 422
    closed = factories.create_warehouse(db, "WH-C", "Closed", is_active=False)
    inactive = _transfer(
        client, manager_headers, warehouse_a, closed, [{"product_id": product.id, "quantity": 1}]
    )
    assert inactive.status_code == 422
    assert factories.stock_of(db, product.id, warehouse_a.id) == 5


def test_transfer_idempotency_key_prevents_double_processing(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    factories.set_stock(db, product, warehouse_a, 10)
    items = [{"product_id": product.id, "quantity": 3}]
    first = _transfer(client, manager_headers, warehouse_a, warehouse_b, items, key="key-123")
    second = _transfer(client, manager_headers, warehouse_a, warehouse_b, items, key="key-123")
    assert first.status_code == second.status_code == 201
    assert second.json() == first.json()
    assert second.headers["idempotent-replayed"] == "true"
    assert factories.stock_of(db, product.id, warehouse_a.id) == 7
    assert db.scalar(select(func.count()).select_from(StockTransfer)) == 1

    reused = _transfer(
        client,
        manager_headers,
        warehouse_a,
        warehouse_b,
        [{"product_id": product.id, "quantity": 1}],
        key="key-123",
    )
    assert reused.status_code == 409


def test_failed_request_does_not_burn_idempotency_key(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    items = [{"product_id": product.id, "quantity": 3}]
    failed = _transfer(client, manager_headers, warehouse_a, warehouse_b, items, key="retry-1")
    assert failed.status_code == 409
    factories.set_stock(db, product, warehouse_a, 3)
    retried = _transfer(client, manager_headers, warehouse_a, warehouse_b, items, key="retry-1")
    assert retried.status_code == 201


# --- queries ------------------------------------------------------------------------------


def test_stock_by_product_and_availability(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    factories.set_stock(db, product, warehouse_a, 6)
    factories.set_stock(db, product, warehouse_b, 4)
    stock = client.get(f"{API}/inventory/products/{product.id}", headers=manager_headers).json()
    assert stock["total_quantity"] == 10
    assert {w["warehouse_code"]: w["quantity"] for w in stock["warehouses"]} == {
        "WH-A": 6,
        "WH-B": 4,
    }
    assert stock["is_low_stock"] is False

    check = client.get(
        f"{API}/inventory/availability",
        headers=manager_headers,
        params={"product_id": product.id, "warehouse_id": warehouse_b.id, "quantity": 5},
    ).json()
    assert check["available_quantity"] == 4
    assert check["is_available"] is False


def test_staff_views_are_scoped_to_assigned_warehouses(
    client: TestClient,
    db: Session,
    admin: Any,
    staff_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    factories.set_stock(db, product, warehouse_a, 6)
    factories.set_stock(db, product, warehouse_b, 4)
    stock = client.get(f"{API}/inventory/products/{product.id}", headers=staff_headers).json()
    assert stock["total_quantity"] == 6
    balances = client.get(f"{API}/inventory", headers=staff_headers).json()
    assert [b["warehouse"]["code"] for b in balances["items"]] == ["WH-A"]
    forbidden = client.get(f"{API}/inventory?warehouse_id={warehouse_b.id}", headers=staff_headers)
    assert forbidden.status_code == 403


def test_movement_history_filters(
    client: TestClient,
    manager_headers: dict[str, str],
    product: Product,
    warehouse_a: Warehouse,
) -> None:
    for quantity in (5, 3):
        client.post(
            f"{API}/inventory/stock-in",
            headers=manager_headers,
            json={"product_id": product.id, "warehouse_id": warehouse_a.id, "quantity": quantity},
        )
    client.post(
        f"{API}/inventory/stock-out",
        headers=manager_headers,
        json={"product_id": product.id, "warehouse_id": warehouse_a.id, "quantity": 2},
    )
    history = client.get(f"{API}/inventory/movements", headers=manager_headers).json()
    assert history["total"] == 3
    assert [m["quantity_delta"] for m in history["items"]] == [-2, 3, 5]  # newest first
    assert history["items"][0]["balance_after"] == 6

    outs = client.get(
        f"{API}/inventory/movements?movement_type=stock_out", headers=manager_headers
    ).json()
    assert outs["total"] == 1

    future = client.get(
        f"{API}/inventory/movements?date_from=2999-01-01", headers=manager_headers
    ).json()
    assert future["total"] == 0

    movement_id = history["items"][0]["id"]
    single = client.get(f"{API}/inventory/movements/{movement_id}", headers=manager_headers)
    assert single.status_code == 200


def test_low_stock_alert_is_sent_in_background(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    notifier: RecordingNotifier,
    product: Product,
    warehouse_a: Warehouse,
) -> None:
    factories.set_stock(db, product, warehouse_a, 8)  # reorder level is 5
    client.post(
        f"{API}/inventory/stock-out",
        headers=manager_headers,
        json={"product_id": product.id, "warehouse_id": warehouse_a.id, "quantity": 2},
    )
    assert notifier.events == []
    client.post(
        f"{API}/inventory/stock-out",
        headers=manager_headers,
        json={"product_id": product.id, "warehouse_id": warehouse_a.id, "quantity": 2},
    )
    assert len(notifier.events) == 1
    event, payload = notifier.events[0]
    assert event == "low_stock_alert"
    assert payload["sku"] == "WID-1"
    assert payload["quantity"] == 4

    low = client.get(f"{API}/inventory/low-stock", headers=manager_headers).json()
    assert [row["sku"] for row in low] == ["WID-1"]
