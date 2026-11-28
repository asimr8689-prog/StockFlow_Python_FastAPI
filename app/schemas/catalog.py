from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import (
    AnyHttpUrl,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)

from app.schemas.common import Code, Money, ORMModel, RefSummary, ShortText, StrictInput

Sku = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_upper=True,
        min_length=2,
        max_length=64,
        pattern=r"^[A-Z0-9][A-Z0-9._-]*$",
    ),
]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]


# --- Categories ------------------------------------------------------------------------


class CategoryCreate(StrictInput):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
    description: Description | None = None


class CategoryUpdate(StrictInput):
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
        | None
    ) = None
    description: Description | None = None


class CategoryRead(ORMModel):
    id: int
    name: str
    description: str | None
    created_at: datetime
    updated_at: datetime


# --- Suppliers -------------------------------------------------------------------------


class SupplierCreate(StrictInput):
    code: Code
    name: ShortText
    contact_name: ShortText | None = None
    email: EmailStr | None = None
    phone: Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)] | None = None
    address: Description | None = None


class SupplierUpdate(StrictInput):
    name: ShortText | None = None
    contact_name: ShortText | None = None
    email: EmailStr | None = None
    phone: Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)] | None = None
    address: Description | None = None
    is_active: bool | None = None


class SupplierRead(ORMModel):
    id: int
    code: str
    name: str
    contact_name: str | None
    email: str | None
    phone: str | None
    address: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


# --- Products --------------------------------------------------------------------------


class _PriceRules(StrictInput):
    @model_validator(mode="after")
    def _selling_not_below_cost(self) -> "_PriceRules":
        cost = getattr(self, "cost_price", None)
        selling = getattr(self, "selling_price", None)
        if cost is not None and selling is not None and selling < cost:
            raise ValueError("selling_price must not be lower than cost_price")
        return self


class ProductCreate(_PriceRules):
    sku: Sku
    name: ShortText
    description: Description | None = None
    category_id: int | None = None
    image_url: AnyHttpUrl | None = None
    unit_of_measure: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)
    ] = "unit"
    cost_price: Money
    selling_price: Money
    reorder_level: int = Field(default=0, ge=0, le=1_000_000)


class ProductUpdate(_PriceRules):
    sku: Sku | None = None
    name: ShortText | None = None
    description: Description | None = None
    category_id: int | None = None
    image_url: AnyHttpUrl | None = None
    unit_of_measure: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)] | None
    ) = None
    cost_price: Money | None = None
    selling_price: Money | None = None
    reorder_level: int | None = Field(default=None, ge=0, le=1_000_000)
    is_active: bool | None = None


class ProductSupplierLink(StrictInput):
    supplier_id: int
    supplier_sku: Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] | None = (
        None
    )
    unit_cost: Money | None = None
    lead_time_days: int | None = Field(default=None, ge=0, le=3650)
    is_preferred: bool = False


class ProductSupplierRead(ORMModel):
    supplier_id: int
    supplier_sku: str | None
    unit_cost: Decimal | None
    lead_time_days: int | None
    is_preferred: bool
    supplier: RefSummary


class ProductRead(ORMModel):
    id: int
    sku: str
    name: str
    description: str | None
    category: RefSummary | None
    image_url: str | None
    unit_of_measure: str
    cost_price: Decimal
    selling_price: Decimal
    reorder_level: int
    is_active: bool
    created_at: datetime
    updated_at: datetime


class ProductDetail(ProductRead):
    supplier_links: list[ProductSupplierRead]


class SupplierProductRead(ORMModel):
    """A product as seen from a supplier's catalogue."""

    product: ProductRead
    supplier_sku: str | None
    unit_cost: Decimal | None
    lead_time_days: int | None
    is_preferred: bool
