from datetime import UTC, date, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product, Warehouse
from tests import factories

API = "/api/v1"


def _seed(db: Session, warehouse_a: Warehouse, warehouse_b: Warehouse) -> None:
    healthy = factories.create_product(db, "OK-1", cost="2.00", price="3.00", reorder_level=5)
    low = factories.create_product(db, "LOW-1", cost="10.00", price="12.00", reorder_level=10)
    factories.create_product(db, "OUT-1", cost="1.00", price="2.00", reorder_level=1)
    factories.create_product(db, "ARCH-1", is_active=False)
    factories.create_supplier(db)
    factories.set_stock(db, healthy, warehouse_a, 100)
    factories.set_stock(db, healthy, warehouse_b, 20)
    factories.set_stock(db, low, warehouse_a, 4)


def test_overview_totals_and_valuation(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    _seed(db, warehouse_a, warehouse_b)
    overview = client.get(f"{API}/reports/overview", headers=manager_headers).json()
    assert overview["total_products"] == 3  # archived products are excluded
    assert overview["total_warehouses"] == 2
    assert overview["total_suppliers"] == 1
    assert overview["total_quantity"] == 124
    assert overview["stock_valuation"] == "280.00"  # 120*2 + 4*10
    assert overview["low_stock_products"] == 1
    assert overview["out_of_stock_products"] == 1

    valuation = client.get(f"{API}/reports/valuation", headers=manager_headers).json()
    assert valuation["total_value"] == "280.00"
    by_code = {row["code"]: row for row in valuation["by_warehouse"]}
    assert by_code["WH-A"]["stock_value"] == "240.00"
    assert by_code["WH-B"]["total_quantity"] == 20


def test_overview_cache_is_invalidated_by_stock_movements(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    _seed(db, warehouse_a, warehouse_b)
    before = client.get(f"{API}/reports/overview", headers=manager_headers).json()
    out_product = db.scalars(select(Product).where(Product.sku == "OUT-1")).one()
    client.post(
        f"{API}/inventory/stock-in",
        headers=manager_headers,
        json={"product_id": out_product.id, "warehouse_id": warehouse_a.id, "quantity": 7},
    )
    after = client.get(f"{API}/reports/overview", headers=manager_headers).json()
    assert after["total_quantity"] == before["total_quantity"] + 7
    assert after["out_of_stock_products"] == 0


def test_low_and_out_of_stock_reports(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    _seed(db, warehouse_a, warehouse_b)
    low = client.get(f"{API}/reports/low-stock", headers=manager_headers).json()
    assert [(r["sku"], r["quantity"]) for r in low] == [("LOW-1", 4)]
    out = client.get(f"{API}/reports/out-of-stock", headers=manager_headers).json()
    assert [r["sku"] for r in out] == ["OUT-1"]
    # Per warehouse: in WH-B, LOW-1 has no stock at all.
    out_b = client.get(
        f"{API}/reports/out-of-stock?warehouse_id={warehouse_b.id}", headers=manager_headers
    ).json()
    assert {r["sku"] for r in out_b} == {"LOW-1", "OUT-1"}


def test_warehouse_reports(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    warehouse_a: Warehouse,
    warehouse_b: Warehouse,
) -> None:
    _seed(db, warehouse_a, warehouse_b)
    rows = client.get(f"{API}/reports/warehouses", headers=manager_headers).json()
    by_code = {row["code"]: row for row in rows}
    assert by_code["WH-A"]["product_count"] == 2
    assert by_code["WH-A"]["total_quantity"] == 104
    assert by_code["WH-A"]["low_stock_count"] == 1
    assert by_code["WH-B"]["stock_value"] == "40.00"

    single = client.get(
        f"{API}/warehouses/{warehouse_a.id}/summary", headers=manager_headers
    ).json()
    assert single["total_quantity"] == 104

    stock = client.get(
        f"{API}/warehouses/{warehouse_a.id}/inventory?in_stock_only=true&sort=-quantity",
        headers=manager_headers,
    ).json()
    assert [b["product"]["sku"] for b in stock["items"]] == ["OK-1", "LOW-1"]


def test_date_filtered_movement_and_purchase_order_reports(
    client: TestClient,
    db: Session,
    manager_headers: dict[str, str],
    warehouse_a: Warehouse,
) -> None:
    product = factories.create_product(db, "MOV-1")
    for path, qty in (("stock-in", 10), ("stock-in", 5), ("stock-out", 3)):
        client.post(
            f"{API}/inventory/{path}",
            headers=manager_headers,
            json={"product_id": product.id, "warehouse_id": warehouse_a.id, "quantity": qty},
        )
    supplier = factories.create_supplier(db, "SUP-R")
    client.post(
        f"{API}/purchase-orders",
        headers=manager_headers,
        json={
            "supplier_id": supplier.id,
            "warehouse_id": warehouse_a.id,
            "items": [{"product_id": product.id, "quantity": 4, "unit_cost": "2.50"}],
        },
    )

    today = datetime.now(UTC).date()
    summary = client.get(
        f"{API}/reports/movements/summary",
        headers=manager_headers,
        params={"date_from": today.isoformat(), "date_to": today.isoformat()},
    ).json()
    rows = {r["movement_type"]: r for r in summary["rows"]}
    assert rows["stock_in"] == {
        "movement_type": "stock_in",
        "movement_count": 2,
        "units_in": 15,
        "units_out": 0,
    }
    assert rows["stock_out"]["units_out"] == 3

    yesterday = (today - timedelta(days=1)).isoformat()
    empty = client.get(
        f"{API}/reports/movements/summary",
        headers=manager_headers,
        params={"date_from": yesterday, "date_to": yesterday},
    ).json()
    assert all(r["movement_count"] == 0 for r in empty["rows"])

    bad_range = client.get(
        f"{API}/reports/movements/summary",
        headers=manager_headers,
        params={"date_from": today.isoformat(), "date_to": date(2000, 1, 1).isoformat()},
    )
    assert bad_range.status_code == 400

    po_summary = client.get(
        f"{API}/reports/purchase-orders",
        headers=manager_headers,
        params={"date_from": today.isoformat()},
    ).json()
    assert po_summary["total_orders"] == 1
    assert po_summary["total_value"] == "10.00"
    drafts = next(r for r in po_summary["by_status"] if r["status"] == "draft")
    assert drafts["order_count"] == 1

    recent = client.get(f"{API}/reports/movements/recent?limit=2", headers=manager_headers).json()
    assert [m["quantity_delta"] for m in recent] == [-3, 5]
