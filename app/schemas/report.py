from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from app.models.enums import MovementType, PurchaseOrderStatus


class InventoryOverview(BaseModel):
    total_products: int
    total_warehouses: int
    total_suppliers: int
    total_quantity: int
    stock_valuation: Decimal
    low_stock_products: int
    out_of_stock_products: int
    generated_at: datetime


class StockLevelRow(BaseModel):
    product_id: int
    sku: str
    name: str
    reorder_level: int
    quantity: int


class ValuationRow(BaseModel):
    warehouse_id: int
    code: str
    name: str
    total_quantity: int
    stock_value: Decimal


class ValuationReport(BaseModel):
    total_quantity: int
    total_value: Decimal
    by_warehouse: list[ValuationRow]


class MovementSummaryRow(BaseModel):
    movement_type: MovementType
    movement_count: int
    units_in: int
    units_out: int


class MovementSummary(BaseModel):
    date_from: date | None
    date_to: date | None
    rows: list[MovementSummaryRow]


class POStatusRow(BaseModel):
    status: PurchaseOrderStatus
    order_count: int
    total_value: Decimal


class PurchaseOrderSummary(BaseModel):
    date_from: date | None
    date_to: date | None
    total_orders: int
    total_value: Decimal
    by_status: list[POStatusRow]


class AuditLogRead(BaseModel):
    id: int
    actor_id: int | None
    action: str
    entity_type: str
    entity_id: str | None
    changes: dict[str, Any] | None
    ip_address: str | None
    request_id: str | None
    created_at: datetime

    model_config = {"from_attributes": True}
