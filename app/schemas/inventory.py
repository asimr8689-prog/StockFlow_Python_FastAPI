from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.models.enums import MovementType
from app.schemas.common import CodedRef, NonNegativeQty, ORMModel, PositiveQty, StrictInput
from app.schemas.user import UserBrief

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
OptionalReason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class ProductRef(ORMModel):
    id: int
    sku: str
    name: str


class StockChangeRequest(StrictInput):
    product_id: int
    warehouse_id: int
    quantity: PositiveQty
    reason: OptionalReason | None = None


class StockAdjustmentRequest(StrictInput):
    """Set the on-hand quantity to a physically counted value."""

    product_id: int
    warehouse_id: int
    counted_quantity: NonNegativeQty
    reason: Reason


class TransferItemIn(StrictInput):
    product_id: int
    quantity: PositiveQty


class TransferRequest(StrictInput):
    source_warehouse_id: int
    destination_warehouse_id: int
    items: list[TransferItemIn] = Field(min_length=1, max_length=100)
    notes: OptionalReason | None = None

    @model_validator(mode="after")
    def _validate(self) -> "TransferRequest":
        if self.source_warehouse_id == self.destination_warehouse_id:
            raise ValueError("source and destination warehouses must be different")
        product_ids = [item.product_id for item in self.items]
        if len(product_ids) != len(set(product_ids)):
            raise ValueError("each product may appear only once per transfer")
        return self


class BalanceRead(ORMModel):
    id: int
    product: ProductRef
    warehouse: CodedRef
    quantity: int
    updated_at: datetime


class MovementRead(ORMModel):
    id: int
    product: ProductRef
    warehouse: CodedRef
    movement_type: MovementType
    quantity_delta: int
    balance_after: int
    reason: str | None
    reference_type: str | None
    reference_id: int | None
    performed_by: UserBrief
    created_at: datetime


class StockOperationResult(BaseModel):
    movement: MovementRead
    balance: BalanceRead


class TransferItemRead(ORMModel):
    id: int
    product: ProductRef
    quantity: int


class TransferRead(ORMModel):
    id: int
    source_warehouse: CodedRef
    destination_warehouse: CodedRef
    notes: str | None
    performed_by: UserBrief
    items: list[TransferItemRead]
    created_at: datetime


class WarehouseStock(BaseModel):
    warehouse_id: int
    warehouse_code: str
    warehouse_name: str
    quantity: int


class ProductStock(BaseModel):
    product_id: int
    sku: str
    name: str
    reorder_level: int
    total_quantity: int
    is_low_stock: bool
    warehouses: list[WarehouseStock]


class AvailabilityRead(BaseModel):
    product_id: int
    warehouse_id: int | None
    available_quantity: int
    requested_quantity: int | None
    is_available: bool | None
