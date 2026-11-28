from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import Field, StringConstraints, model_validator

from app.models.enums import PurchaseOrderStatus
from app.schemas.common import CodedRef, Money, ORMModel, PositiveQty, StrictInput
from app.schemas.inventory import ProductRef
from app.schemas.user import UserBrief

Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class POItemIn(StrictInput):
    product_id: int
    quantity: PositiveQty
    unit_cost: Money


class _UniqueProducts(StrictInput):
    @model_validator(mode="after")
    def _unique(self) -> "_UniqueProducts":
        items = getattr(self, "items", None)
        if items:
            ids = [item.product_id for item in items]
            if len(ids) != len(set(ids)):
                raise ValueError("each product may appear only once per purchase order")
        return self


class POCreate(_UniqueProducts):
    supplier_id: int
    warehouse_id: int = Field(description="Destination warehouse for received goods")
    expected_date: date | None = None
    notes: Notes | None = None
    items: list[POItemIn] = Field(default_factory=list, max_length=200)


class POUpdate(_UniqueProducts):
    """Only allowed while the order is a draft. ``items`` (if given) replaces all lines."""

    supplier_id: int | None = None
    warehouse_id: int | None = None
    expected_date: date | None = None
    notes: Notes | None = None
    items: list[POItemIn] | None = Field(default=None, max_length=200)


class PODecision(StrictInput):
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class POReject(StrictInput):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class ReceiptLineIn(StrictInput):
    item_id: int = Field(description="Purchase order item id")
    quantity: PositiveQty


class POReceiveRequest(StrictInput):
    reference: Reference = Field(description="Delivery note / GRN number; unique per order")
    items: list[ReceiptLineIn] = Field(min_length=1, max_length=200)
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None

    @model_validator(mode="after")
    def _unique_lines(self) -> "POReceiveRequest":
        ids = [line.item_id for line in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("each order item may appear only once per receipt")
        return self


class POItemRead(ORMModel):
    id: int
    product: ProductRef
    quantity_ordered: int
    quantity_received: int
    quantity_outstanding: int
    unit_cost: Decimal
    line_total: Decimal


class ReceiptItemRead(ORMModel):
    id: int
    purchase_order_item_id: int
    quantity: int


class ReceiptRead(ORMModel):
    id: int
    reference: str
    notes: str | None
    received_by: UserBrief
    items: list[ReceiptItemRead]
    created_at: datetime


class POSummaryRead(ORMModel):
    id: int
    po_number: str | None
    status: PurchaseOrderStatus
    supplier: CodedRef
    warehouse: CodedRef
    expected_date: date | None
    total_amount: Decimal
    created_at: datetime
    updated_at: datetime


class PORead(POSummaryRead):
    notes: str | None
    created_by: UserBrief
    submitted_at: datetime | None
    decided_by: UserBrief | None
    decided_at: datetime | None
    decision_note: str | None
    cancelled_at: datetime | None
    received_at: datetime | None
    items: list[POItemRead]
    receipts: list[ReceiptRead]
