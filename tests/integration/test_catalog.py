from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog
from tests import factories

API = "/api/v1"


def _create_product(client: TestClient, headers: dict[str, str], **overrides: Any) -> Any:
    payload: dict[str, Any] = {
        "sku": "lap-001",
        "name": "Laptop 14",
        "cost_price": "700.00",
        "selling_price": "999.00",
        "reorder_level": 3,
    }
    payload.update(overrides)
    return client.post(f"{API}/products", headers=headers, json=payload)


# --- products -----------------------------------------------------------------------------


def test_create_and_retrieve_product(
    client: TestClient, db: Session, manager_headers: dict[str, str]
) -> None:
    category = factories.create_category(db, "Computers")
    response = _create_product(
        client,
        manager_headers,
        category_id=category.id,
        image_url="https://cdn.example.com/lap.png",
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["sku"] == "LAP-001"
    assert created["category"] == {"id": category.id, "name": "Computers"}
    assert created["cost_price"] == "700.00"

    fetched = client.get(f"{API}/products/{created['id']}", headers=manager_headers)
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Laptop 14"


def test_duplicate_sku_is_rejected_case_insensitively(
    client: TestClient, manager_headers: dict[str, str]
) -> None:
    assert _create_product(client, manager_headers).status_code == 201
    duplicate = _create_product(client, manager_headers, sku="LAP-001", name="Other")
    assert duplicate.status_code == 409
    assert "LAP-001" in duplicate.json()["error"]["message"]


def test_unknown_category_is_404(client: TestClient, manager_headers: dict[str, str]) -> None:
    assert _create_product(client, manager_headers, category_id=999).status_code == 404


def test_update_product_and_cache_is_invalidated(
    client: TestClient, manager_headers: dict[str, str]
) -> None:
    product_id = _create_product(client, manager_headers).json()["id"]
    # Prime the cache.
    assert client.get(f"{API}/products/{product_id}", headers=manager_headers).json()["name"] == (
        "Laptop 14"
    )
    response = client.patch(
        f"{API}/products/{product_id}",
        headers=manager_headers,
        json={"name": "Laptop 14 Pro", "selling_price": "1099.00"},
    )
    assert response.status_code == 200
    fetched = client.get(f"{API}/products/{product_id}", headers=manager_headers).json()
    assert fetched["name"] == "Laptop 14 Pro"
    assert fetched["selling_price"] == "1099.00"


def test_update_rejects_price_below_cost(
    client: TestClient, manager_headers: dict[str, str]
) -> None:
    product_id = _create_product(client, manager_headers).json()["id"]
    response = client.patch(
        f"{API}/products/{product_id}", headers=manager_headers, json={"selling_price": "1.00"}
    )
    assert response.status_code == 422


def test_archive_product_hides_it_from_default_listing(
    client: TestClient, manager_headers: dict[str, str]
) -> None:
    product_id = _create_product(client, manager_headers).json()["id"]
    archived = client.delete(f"{API}/products/{product_id}", headers=manager_headers)
    assert archived.status_code == 200
    assert archived.json()["is_active"] is False

    active = client.get(f"{API}/products", headers=manager_headers).json()
    assert active["total"] == 0
    archived_list = client.get(f"{API}/products?is_active=false", headers=manager_headers).json()
    assert [p["id"] for p in archived_list["items"]] == [product_id]
    # Still retrievable for history.
    assert client.get(f"{API}/products/{product_id}", headers=manager_headers).status_code == 200


def test_search_filter_pagination_and_sorting(
    client: TestClient, db: Session, staff_headers: dict[str, str]
) -> None:
    tools = factories.create_category(db, "Tools")
    for i in range(1, 13):
        factories.create_product(
            db, f"SKU-{i:03d}", name=f"Hammer {i:02d}", category=tools if i % 2 else None
        )
    factories.create_product(db, "SCR-001", name="Screwdriver 100% steel")

    page1 = client.get(f"{API}/products?page=1&page_size=5&sort=name", headers=staff_headers).json()
    assert page1["total"] == 13
    assert page1["pages"] == 3
    assert len(page1["items"]) == 5
    assert page1["items"][0]["name"] == "Hammer 01"

    page3 = client.get(f"{API}/products?page=3&page_size=5&sort=name", headers=staff_headers).json()
    assert len(page3["items"]) == 3

    search = client.get(f"{API}/products?q=hammer 1", headers=staff_headers).json()
    assert {p["name"] for p in search["items"]} == {"Hammer 10", "Hammer 11", "Hammer 12"}

    literal = client.get(f"{API}/products?q=100%25", headers=staff_headers).json()
    assert [p["sku"] for p in literal["items"]] == ["SCR-001"]

    by_sku = client.get(f"{API}/products?q=sku-012", headers=staff_headers).json()
    assert by_sku["total"] == 1

    in_category = client.get(f"{API}/products?category_id={tools.id}", headers=staff_headers).json()
    assert in_category["total"] == 6

    desc = client.get(f"{API}/products?sort=-sku&page_size=1", headers=staff_headers).json()
    assert desc["items"][0]["sku"] == "SKU-012"


def test_invalid_sort_field_is_rejected(client: TestClient, staff_headers: dict[str, str]) -> None:
    response = client.get(f"{API}/products?sort=hashed_password", headers=staff_headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_sort"


def test_page_size_is_capped(client: TestClient, staff_headers: dict[str, str]) -> None:
    assert client.get(f"{API}/products?page_size=1000", headers=staff_headers).status_code == 422


def test_product_changes_are_audited(
    client: TestClient, db: Session, manager_headers: dict[str, str]
) -> None:
    product_id = _create_product(client, manager_headers).json()["id"]
    client.patch(f"{API}/products/{product_id}", headers=manager_headers, json={"name": "New"})
    actions = db.scalars(
        select(AuditLog.action)
        .where(AuditLog.entity_type == "product", AuditLog.entity_id == str(product_id))
        .order_by(AuditLog.id)
    ).all()
    assert actions == ["product.created", "product.updated"]
    update = db.scalars(select(AuditLog).where(AuditLog.action == "product.updated")).one()
    assert update.changes == {"name": {"from": "Laptop 14", "to": "New"}}
    assert update.request_id


# --- categories ---------------------------------------------------------------------------


def test_category_crud_and_safe_delete(
    client: TestClient, db: Session, admin_headers: dict[str, str]
) -> None:
    created = client.post(f"{API}/categories", headers=admin_headers, json={"name": "Audio"})
    assert created.status_code == 201
    category_id = created.json()["id"]

    duplicate = client.post(f"{API}/categories", headers=admin_headers, json={"name": "audio"})
    assert duplicate.status_code == 409

    listed = client.get(f"{API}/categories", headers=admin_headers).json()
    assert [c["name"] for c in listed["items"]] == ["Audio"]

    renamed = client.patch(
        f"{API}/categories/{category_id}", headers=admin_headers, json={"name": "Audio & Video"}
    )
    assert renamed.json()["name"] == "Audio & Video"
    # The cached listing must reflect the rename.
    listed = client.get(f"{API}/categories", headers=admin_headers).json()
    assert [c["name"] for c in listed["items"]] == ["Audio & Video"]

    category = db.get(factories.Category, category_id)
    assert category is not None
    factories.create_product(db, "SPK-1", category=category)
    blocked = client.delete(f"{API}/categories/{category_id}", headers=admin_headers)
    assert blocked.status_code == 409

    empty = client.post(f"{API}/categories", headers=admin_headers, json={"name": "Empty"}).json()
    assert (
        client.delete(f"{API}/categories/{empty['id']}", headers=admin_headers).status_code == 204
    )


# --- suppliers ----------------------------------------------------------------------------


def test_supplier_lifecycle_and_product_links(
    client: TestClient, db: Session, manager_headers: dict[str, str]
) -> None:
    created = client.post(
        f"{API}/suppliers",
        headers=manager_headers,
        json={
            "code": "nord-1",
            "name": "Nordic Parts",
            "contact_name": "Ola",
            "email": "Sales@Nordic.example.com",
            "phone": "+47 123",
        },
    )
    assert created.status_code == 201, created.text
    supplier = created.json()
    assert supplier["code"] == "NORD-1"
    assert supplier["email"] == "sales@nordic.example.com"

    dup = client.post(
        f"{API}/suppliers", headers=manager_headers, json={"code": "NORD-1", "name": "Again"}
    )
    assert dup.status_code == 409

    product = factories.create_product(db, "BOLT-1")
    link = client.put(
        f"{API}/products/{product.id}/suppliers",
        headers=manager_headers,
        json={"supplier_id": supplier["id"], "supplier_sku": "NB-77", "unit_cost": "0.40"},
    )
    assert link.status_code == 200, link.text

    detail = client.get(f"{API}/products/{product.id}", headers=manager_headers).json()
    assert detail["supplier_links"][0]["supplier"]["name"] == "Nordic Parts"

    by_supplier = client.get(
        f"{API}/products?supplier_id={supplier['id']}", headers=manager_headers
    ).json()
    assert by_supplier["total"] == 1

    catalogue = client.get(
        f"{API}/suppliers/{supplier['id']}/products", headers=manager_headers
    ).json()
    assert catalogue["items"][0]["product"]["sku"] == "BOLT-1"

    unlink = client.delete(
        f"{API}/products/{product.id}/suppliers/{supplier['id']}", headers=manager_headers
    )
    assert unlink.status_code == 204

    archived = client.delete(f"{API}/suppliers/{supplier['id']}", headers=manager_headers)
    assert archived.json()["is_active"] is False
    relink = client.put(
        f"{API}/products/{product.id}/suppliers",
        headers=manager_headers,
        json={"supplier_id": supplier["id"]},
    )
    assert relink.status_code == 422
