from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.schemas.common import Code, ORMModel, ShortText, StrictInput

Address = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class WarehouseCreate(StrictInput):
    code: Code
    name: ShortText
    address: Address | None = None


class WarehouseUpdate(StrictInput):
    name: ShortText | None = None
    address: Address | None = None


class WarehouseRead(ORMModel):
    id: int
    code: str
    name: str
    address: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class WarehouseSummary(BaseModel):
    warehouse_id: int
    code: str
    name: str
    is_active: bool
    product_count: int
    total_quantity: int
    stock_value: Decimal
    low_stock_count: int
    out_of_stock_count: int
