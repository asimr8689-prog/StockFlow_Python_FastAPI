from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas.auth import RegisterRequest
from app.schemas.catalog import ProductCreate
from app.schemas.inventory import TransferRequest
from app.schemas.purchase_order import POCreate, POReceiveRequest


def test_register_normalises_email_and_requires_strong_password() -> None:
    data = RegisterRequest(email="  Jane@Example.COM ", full_name="Jane", password="LongEnough123")
    assert data.email == "jane@example.com"
    with pytest.raises(ValidationError):
        RegisterRequest(email="a@b.co", full_name="Jane", password="short1")
    with pytest.raises(ValidationError):
        RegisterRequest(email="a@b.co", full_name="Jane", password="no-digits-at-all")


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(
            email="a@b.co",
            full_name="Jane",
            password="LongEnough123",
            role="admin",  # type: ignore[call-arg]
        )


def _product(**overrides: object) -> ProductCreate:
    values: dict[str, object] = {
        "sku": " ab-100 ",
        "name": "Widget",
        "cost_price": Decimal("10.00"),
        "selling_price": Decimal("12.50"),
    }
    values.update(overrides)
    return ProductCreate(**values)  # type: ignore[arg-type]


def test_sku_is_normalised_to_upper_case() -> None:
    assert _product().sku == "AB-100"


@pytest.mark.parametrize(
    "overrides",
    [
        {"sku": "bad sku"},
        {"cost_price": Decimal("-1")},
        {"cost_price": Decimal("1.234")},
        {"selling_price": Decimal("5.00")},  # below cost
        {"reorder_level": -1},
        {"image_url": "not-a-url"},
    ],
)
def test_invalid_products_are_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _product(**overrides)


def test_transfer_validation() -> None:
    with pytest.raises(ValidationError):
        TransferRequest(
            source_warehouse_id=1,
            destination_warehouse_id=1,
            items=[{"product_id": 1, "quantity": 1}],  # type: ignore[list-item]
        )
    with pytest.raises(ValidationError):
        TransferRequest(
            source_warehouse_id=1,
            destination_warehouse_id=2,
            items=[{"product_id": 1, "quantity": 1}, {"product_id": 1, "quantity": 2}],  # type: ignore[list-item]
        )
    with pytest.raises(ValidationError):
        TransferRequest(
            source_warehouse_id=1,
            destination_warehouse_id=2,
            items=[{"product_id": 1, "quantity": 0}],  # type: ignore[list-item]
        )


def test_purchase_order_rejects_duplicate_lines() -> None:
    with pytest.raises(ValidationError):
        POCreate(
            supplier_id=1,
            warehouse_id=1,
            items=[
                {"product_id": 1, "quantity": 1, "unit_cost": "1.00"},  # type: ignore[list-item]
                {"product_id": 1, "quantity": 2, "unit_cost": "1.00"},  # type: ignore[list-item]
            ],
        )
    with pytest.raises(ValidationError):
        POReceiveRequest(
            reference="GRN-1",
            items=[{"item_id": 1, "quantity": 1}, {"item_id": 1, "quantity": 1}],  # type: ignore[list-item]
        )
