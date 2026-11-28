from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, InventoryMovement, Product, Supplier, Warehouse
from tests import factories

API = "/api/v1"


@pytest.fixture
def supplier(db: Session) -> Supplier:
    return factories.create_supplier(db)


@pytest.fixture
def products(db: Session) -> list[Product]:
    return [factories.create_product(db, "PO-A"), factories.create_product(db, "PO-B")]


def _create_po(
    client: TestClient,
    headers: dict[str, str],
    supplier: Supplier,
    warehouse: Warehouse,
    products: list[Product],
) -> Any:
    response = client.post(
        f"{API}/purchase-orders",
        headers=headers,
        json={
            "supplier_id": supplier.id,
            "warehouse_id": warehouse.id,
            "expected_date": "2026-12-01",
            "items": [
                {"product_id": products[0].id, "quantity": 10, "unit_cost": "4.50"},
                {"product_id": products[1].id, "quantity": 5, "unit_cost": "10.00"},
            ],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _approved_po(
    client: TestClient,
    manager_headers: dict[str, str],
    admin_headers: dict[str, str],
    supplier: Supplier,
    warehouse: Warehouse,
    products: list[Product],
) -> Any:
    po = _create_po(client, manager_headers, supplier, warehouse, products)
    assert (
        client.post(f"{API}/purchase-orders/{po['id']}/submit", headers=manager_headers).status_code
        == 200
    )
    approved = client.post(f"{API}/purchase-orders/{po['id']}/approve", headers=admin_headers)
    assert approved.status_code == 200, approved.text
    return approved.json()


def _receive(
    client: TestClient,
    headers: dict[str, str],
    po: Any,
    reference: str,
    lines: list[tuple[int, int]],
    key: str | None = None,
) -> Any:
    extra = {"Idempotency-Key": key} if key else {}
    return client.post(
        f"{API}/purchase-orders/{po['id']}/receive",
        headers={**headers, **extra},
        json={
            "reference": reference,
            "items": [{"item_id": po["items"][i]["id"], "quantity": q} for i, q in lines],
        },
    )


def test_create_purchase_order(
    client: TestClient,
    manager_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    po = _create_po(client, manager_headers, supplier, warehouse_a, products)
    assert po["status"] == "draft"
    assert po["po_number"] == f"PO-{po['id']:06d}"
    assert po["total_amount"] == "95.00"
    assert [i["quantity_outstanding"] for i in po["items"]] == [10, 5]


def test_submit_and_approve(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    admin_headers: dict[str, str],
    admin: Any,
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    po = _approved_po(client, manager_headers, admin_headers, supplier, warehouse_a, products)
    assert po["status"] == "approved"
    assert po["decided_by"]["id"] == admin.id
    assert po["submitted_at"] is not None
    actions = db.scalars(
        select(AuditLog.action)
        .where(AuditLog.entity_type == "purchase_order", AuditLog.entity_id == str(po["id"]))
        .order_by(AuditLog.id)
    ).all()
    assert actions == [
        "purchase_order.created",
        "purchase_order.submitted",
        "purchase_order.approved",
    ]


def test_manager_cannot_approve(
    client: TestClient,
    manager_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    po = _create_po(client, manager_headers, supplier, warehouse_a, products)
    client.post(f"{API}/purchase-orders/{po['id']}/submit", headers=manager_headers)
    response = client.post(f"{API}/purchase-orders/{po['id']}/approve", headers=manager_headers)
    assert response.status_code == 403


def test_partial_then_full_receipt_updates_stock_through_ledger(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    admin_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    po = _approved_po(client, manager_headers, admin_headers, supplier, warehouse_a, products)

    partial = _receive(client, manager_headers, po, "GRN-1", [(0, 4)])
    assert partial.status_code == 201, partial.text
    body = partial.json()
    assert body["status"] == "partially_received"
    assert body["items"][0]["quantity_received"] == 4
    assert body["items"][0]["quantity_outstanding"] == 6
    assert factories.stock_of(db, products[0].id, warehouse_a.id) == 4

    full = _receive(client, manager_headers, po, "GRN-2", [(0, 6), (1, 5)])
    assert full.status_code == 201, full.text
    assert full.json()["status"] == "received"
    assert full.json()["received_at"] is not None
    assert len(full.json()["receipts"]) == 2
    assert factories.stock_of(db, products[0].id, warehouse_a.id) == 10
    assert factories.stock_of(db, products[1].id, warehouse_a.id) == 5

    movements = db.scalars(
        select(InventoryMovement).where(
            InventoryMovement.reference_type == "purchase_order_receipt"
        )
    ).all()
    assert len(movements) == 3
    assert {m.movement_type.value for m in movements} == {"purchase_receipt"}


def test_duplicate_receipt_reference_is_rejected(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    admin_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    po = _approved_po(client, manager_headers, admin_headers, supplier, warehouse_a, products)
    assert _receive(client, manager_headers, po, "GRN-1", [(0, 2)]).status_code == 201
    duplicate = _receive(client, manager_headers, po, "GRN-1", [(0, 2)])
    assert duplicate.status_code == 409
    assert factories.stock_of(db, products[0].id, warehouse_a.id) == 2


def test_idempotent_receipt_replay(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    admin_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    po = _approved_po(client, manager_headers, admin_headers, supplier, warehouse_a, products)
    first = _receive(client, manager_headers, po, "GRN-9", [(1, 5)], key="rcv-1")
    replay = _receive(client, manager_headers, po, "GRN-9", [(1, 5)], key="rcv-1")
    assert first.status_code == replay.status_code == 201
    assert replay.headers["idempotent-replayed"] == "true"
    assert replay.json() == first.json()
    assert factories.stock_of(db, products[1].id, warehouse_a.id) == 5


def test_over_receipt_is_rejected(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    admin_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    po = _approved_po(client, manager_headers, admin_headers, supplier, warehouse_a, products)
    response = _receive(client, manager_headers, po, "GRN-1", [(1, 6)])
    assert response.status_code == 422
    assert response.json()["error"]["details"]["outstanding"] == 5
    assert factories.stock_of(db, products[1].id, warehouse_a.id) == 0


@pytest.mark.parametrize("action", ["approve", "receive"])
def test_invalid_lifecycle_transitions_on_draft(
    client: TestClient,
    manager_headers: dict[str, str],
    admin_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
    action: str,
) -> None:
    po = _create_po(client, manager_headers, supplier, warehouse_a, products)
    if action == "approve":
        response = client.post(f"{API}/purchase-orders/{po['id']}/approve", headers=admin_headers)
    else:
        response = _receive(client, admin_headers, po, "GRN-1", [(0, 1)])
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "invalid_state_transition"


def test_cannot_cancel_after_goods_received(
    client: TestClient,
    manager_headers: dict[str, str],
    admin_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    po = _approved_po(client, manager_headers, admin_headers, supplier, warehouse_a, products)
    _receive(client, manager_headers, po, "GRN-1", [(0, 1)])
    response = client.post(f"{API}/purchase-orders/{po['id']}/cancel", headers=manager_headers)
    assert response.status_code == 409


def test_reject_and_cancel(
    client: TestClient,
    manager_headers: dict[str, str],
    admin_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    rejected_po = _create_po(client, manager_headers, supplier, warehouse_a, products)
    client.post(f"{API}/purchase-orders/{rejected_po['id']}/submit", headers=manager_headers)
    rejected = client.post(
        f"{API}/purchase-orders/{rejected_po['id']}/reject",
        headers=admin_headers,
        json={"reason": "Prices too high"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["decision_note"] == "Prices too high"
    again = client.post(f"{API}/purchase-orders/{rejected_po['id']}/approve", headers=admin_headers)
    assert again.status_code == 409

    cancelled_po = _create_po(client, manager_headers, supplier, warehouse_a, products)
    cancelled = client.post(
        f"{API}/purchase-orders/{cancelled_po['id']}/cancel",
        headers=manager_headers,
        json={"note": "Not needed"},
    )
    assert cancelled.json()["status"] == "cancelled"


def test_draft_editing_rules(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    po = _create_po(client, manager_headers, supplier, warehouse_a, products)
    extra = factories.create_product(db, "PO-C")

    added = client.put(
        f"{API}/purchase-orders/{po['id']}/items",
        headers=manager_headers,
        json={"product_id": extra.id, "quantity": 2, "unit_cost": "1.00"},
    )
    assert added.status_code == 200
    assert len(added.json()["items"]) == 3

    removed = client.delete(
        f"{API}/purchase-orders/{po['id']}/items/{added.json()['items'][2]['id']}",
        headers=manager_headers,
    )
    assert len(removed.json()["items"]) == 2

    replaced = client.patch(
        f"{API}/purchase-orders/{po['id']}",
        headers=manager_headers,
        json={
            "notes": "Rush order",
            "items": [{"product_id": products[0].id, "quantity": 1, "unit_cost": "4.00"}],
        },
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["notes"] == "Rush order"
    assert replaced.json()["total_amount"] == "4.00"

    client.post(f"{API}/purchase-orders/{po['id']}/submit", headers=manager_headers)
    locked = client.patch(
        f"{API}/purchase-orders/{po['id']}", headers=manager_headers, json={"notes": "late"}
    )
    assert locked.status_code == 409


def test_empty_order_cannot_be_submitted(
    client: TestClient, manager_headers: dict[str, str], supplier: Supplier, warehouse_a: Warehouse
) -> None:
    created = client.post(
        f"{API}/purchase-orders",
        headers=manager_headers,
        json={"supplier_id": supplier.id, "warehouse_id": warehouse_a.id},
    ).json()
    response = client.post(f"{API}/purchase-orders/{created['id']}/submit", headers=manager_headers)
    assert response.status_code == 422


def test_listing_and_supplier_purchase_history(
    client: TestClient,
    manager_headers: dict[str, str],
    supplier: Supplier,
    warehouse_a: Warehouse,
    products: list[Product],
) -> None:
    for _ in range(3):
        _create_po(client, manager_headers, supplier, warehouse_a, products)
    listing = client.get(f"{API}/purchase-orders?status=draft", headers=manager_headers).json()
    assert listing["total"] == 3
    history = client.get(
        f"{API}/suppliers/{supplier.id}/purchase-orders", headers=manager_headers
    ).json()
    assert history["total"] == 3
