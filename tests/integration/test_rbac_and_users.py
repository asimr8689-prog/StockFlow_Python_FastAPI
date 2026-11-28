"""Role-based access control is enforced by the API, not just documented."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import User, Warehouse
from tests import factories

API = "/api/v1"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/users", None),
        ("post", "/products", {"sku": "X-1", "name": "X", "cost_price": "1", "selling_price": "2"}),
        ("post", "/categories", {"name": "Tools"}),
        ("post", "/warehouses", {"code": "WH-Z", "name": "Z"}),
        ("get", "/suppliers", None),
        (
            "post",
            "/inventory/adjustments",
            {"product_id": 1, "warehouse_id": 1, "counted_quantity": 1, "reason": "count"},
        ),
        (
            "post",
            "/inventory/transfers",
            {
                "source_warehouse_id": 1,
                "destination_warehouse_id": 2,
                "items": [{"product_id": 1, "quantity": 1}],
            },
        ),
        ("get", "/purchase-orders", None),
        ("get", "/reports/overview", None),
        ("get", "/audit-logs", None),
    ],
)
def test_staff_is_forbidden(
    client: TestClient,
    staff_headers: dict[str, str],
    method: str,
    path: str,
    body: dict[str, object] | None,
) -> None:
    response = client.request(method, f"{API}{path}", headers=staff_headers, json=body)
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "forbidden"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/users"),
        ("get", "/audit-logs"),
        ("post", "/purchase-orders/1/approve"),
        ("post", "/categories"),
    ],
)
def test_manager_cannot_use_admin_only_endpoints(
    client: TestClient, manager_headers: dict[str, str], method: str, path: str
) -> None:
    body = {"name": "Tools"} if path == "/categories" else None
    response = client.request(method, f"{API}{path}", headers=manager_headers, json=body)
    assert response.status_code == 403


def test_admin_creates_user_with_role_and_warehouses(
    client: TestClient, admin_headers: dict[str, str], warehouse_a: Warehouse
) -> None:
    response = client.post(
        f"{API}/users",
        headers=admin_headers,
        json={
            "email": "picker@example.com",
            "full_name": "Picker One",
            "password": "Picker-Pass-123",
            "role": "staff",
            "warehouse_ids": [warehouse_a.id],
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["role"] == "staff"
    assert [w["code"] for w in body["warehouses"]] == ["WH-A"]

    listing = client.get(f"{API}/users?role=staff&q=picker", headers=admin_headers).json()
    assert listing["total"] == 1


def test_role_change_invalidates_existing_tokens(
    client: TestClient,
    admin_headers: dict[str, str],
    manager: User,
    manager_headers: dict[str, str],
) -> None:
    assert client.get(f"{API}/reports/overview", headers=manager_headers).status_code == 200
    response = client.patch(
        f"{API}/users/{manager.id}", headers=admin_headers, json={"role": "staff"}
    )
    assert response.status_code == 200
    assert response.json()["role"] == "staff"
    # The old token embedded the old role; it must not keep working.
    assert client.get(f"{API}/auth/me", headers=manager_headers).status_code == 401


def test_admin_cannot_demote_or_deactivate_self(
    client: TestClient, admin: User, admin_headers: dict[str, str]
) -> None:
    demote = client.patch(f"{API}/users/{admin.id}", headers=admin_headers, json={"role": "staff"})
    assert demote.status_code == 422
    deactivate = client.patch(
        f"{API}/users/{admin.id}", headers=admin_headers, json={"is_active": False}
    )
    assert deactivate.status_code == 422


def test_deactivating_user_blocks_them(
    client: TestClient,
    admin_headers: dict[str, str],
    staff: User,
    staff_headers: dict[str, str],
) -> None:
    response = client.patch(
        f"{API}/users/{staff.id}", headers=admin_headers, json={"is_active": False}
    )
    assert response.status_code == 200
    assert client.get(f"{API}/auth/me", headers=staff_headers).status_code == 401


def test_staff_sees_only_assigned_warehouses(
    client: TestClient,
    staff_headers: dict[str, str],
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    listing = client.get(f"{API}/warehouses", headers=staff_headers).json()
    assert [w["code"] for w in listing["items"]] == ["WH-A"]
    assert (
        client.get(f"{API}/warehouses/{warehouse_b.id}", headers=staff_headers).status_code == 403
    )


def test_staff_cannot_move_stock_in_unassigned_warehouse(
    client: TestClient, db: Session, staff_headers: dict[str, str], warehouse_b: Warehouse
) -> None:
    product = factories.create_product(db)
    response = client.post(
        f"{API}/inventory/stock-in",
        headers=staff_headers,
        json={"product_id": product.id, "warehouse_id": warehouse_b.id, "quantity": 5},
    )
    assert response.status_code == 403
    assert factories.stock_of(db, product.id, warehouse_b.id) == 0


def test_assign_warehouses(
    client: TestClient,
    admin_headers: dict[str, str],
    staff: User,
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    response = client.put(
        f"{API}/users/{staff.id}/warehouses",
        headers=admin_headers,
        json={"warehouse_ids": [warehouse_a.id, warehouse_b.id]},
    )
    assert response.status_code == 200
    assert sorted(w["code"] for w in response.json()["warehouses"]) == ["WH-A", "WH-B"]
    bad = client.put(
        f"{API}/users/{staff.id}/warehouses", headers=admin_headers, json={"warehouse_ids": [999]}
    )
    assert bad.status_code == 404
