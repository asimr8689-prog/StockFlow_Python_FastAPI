"""Cross-cutting behaviour: health checks, error envelope, headers, limits, audit log API,
warehouse management and migration/model consistency."""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.session import engine
from app.models import Warehouse
from tests import factories

API = "/api/v1"


def test_health_endpoints(client: TestClient) -> None:
    assert client.get("/health").json()["status"] == "ok"
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"]["database"] == "ok"
    assert client.get(f"{API}/health/ready").status_code == 200


def test_openapi_docs_are_served(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200
    schema = client.get(f"{API}/openapi.json").json()
    assert "/api/v1/inventory/transfers" in schema["paths"]
    assert "/api/v1/purchase-orders/{po_id}/receive" in schema["paths"]


def test_request_id_and_security_headers(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "trace-abc-123"})
    assert response.headers["x-request-id"] == "trace-abc-123"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    generated = client.get("/health", headers={"X-Request-ID": "bad id with spaces"})
    assert generated.headers["x-request-id"] != "bad id with spaces"


def test_not_found_uses_error_envelope(client: TestClient, manager_headers: dict[str, str]) -> None:
    response = client.get(f"{API}/products/12345", headers=manager_headers)
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers["x-request-id"]
    unknown_route = client.get(f"{API}/does-not-exist")
    assert unknown_route.status_code == 404
    assert unknown_route.json()["error"]["code"] == "not_found"


def test_oversized_body_is_rejected(client: TestClient, admin_headers: dict[str, str]) -> None:
    huge = "x" * (1_048_576 + 10)
    response = client.post(
        f"{API}/categories",
        headers={**admin_headers, "Content-Type": "application/json"},
        content=f'{{"name": "{huge}"}}',
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


def test_cors_allows_configured_origin_only(client: TestClient) -> None:
    allowed = client.options(
        f"{API}/products",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"},
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
    denied = client.options(
        f"{API}/products",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in denied.headers


def test_warehouse_management(
    client: TestClient, db: Session, admin_headers: dict[str, str]
) -> None:
    created = client.post(
        f"{API}/warehouses",
        headers=admin_headers,
        json={"code": "wh-n", "name": "North", "address": "1 Dock Road"},
    )
    assert created.status_code == 201
    warehouse_id = created.json()["id"]
    assert created.json()["code"] == "WH-N"
    dup = client.post(
        f"{API}/warehouses", headers=admin_headers, json={"code": "WH-N", "name": "x"}
    )
    assert dup.status_code == 409

    renamed = client.patch(
        f"{API}/warehouses/{warehouse_id}", headers=admin_headers, json={"name": "North Hub"}
    )
    assert renamed.json()["name"] == "North Hub"

    warehouse = db.get(Warehouse, warehouse_id)
    assert warehouse is not None
    product = factories.create_product(db)
    factories.set_stock(db, product, warehouse, 3)
    blocked = client.post(f"{API}/warehouses/{warehouse_id}/deactivate", headers=admin_headers)
    assert blocked.status_code == 409

    factories.set_stock(db, product, warehouse, 0)
    deactivated = client.post(f"{API}/warehouses/{warehouse_id}/deactivate", headers=admin_headers)
    assert deactivated.json()["is_active"] is False
    reactivated = client.post(f"{API}/warehouses/{warehouse_id}/activate", headers=admin_headers)
    assert reactivated.json()["is_active"] is True


def test_audit_log_api_is_filterable(
    client: TestClient, admin: object, admin_headers: dict[str, str]
) -> None:
    client.post(f"{API}/categories", headers=admin_headers, json={"name": "Garden"})
    client.post(f"{API}/warehouses", headers=admin_headers, json={"code": "WH-G", "name": "G"})
    logs = client.get(f"{API}/audit-logs?entity_type=category", headers=admin_headers).json()
    assert logs["total"] == 1
    entry = logs["items"][0]
    assert entry["action"] == "category.created"
    assert entry["actor_id"] == admin.id  # type: ignore[attr-defined]
    assert entry["changes"] == {"name": "Garden"}


def test_migrations_match_models() -> None:
    """Alembic head must create exactly what the SQLAlchemy models describe."""
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": False})
        diffs = compare_metadata(context, Base.metadata)
    assert diffs == [], f"Models and migrations differ: {diffs}"


def test_seed_script_is_idempotent(db: Session) -> None:
    from sqlalchemy import func, select

    from app.models import InventoryMovement, Product, PurchaseOrder, User
    from scripts.seed import seed

    first = seed(db, "Demo-Password-123")
    assert first["products"] >= 15
    counts = (
        db.scalar(select(func.count()).select_from(User)),
        db.scalar(select(func.count()).select_from(Product)),
        db.scalar(select(func.count()).select_from(InventoryMovement)),
        db.scalar(select(func.count()).select_from(PurchaseOrder)),
    )
    assert counts[0] == 4
    assert counts[3] == 3

    second = seed(db, "Demo-Password-123")
    assert all(value == 0 for value in second.values())
    assert counts == (
        db.scalar(select(func.count()).select_from(User)),
        db.scalar(select(func.count()).select_from(Product)),
        db.scalar(select(func.count()).select_from(InventoryMovement)),
        db.scalar(select(func.count()).select_from(PurchaseOrder)),
    )
