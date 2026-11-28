from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.core.dependencies import DbSession, require_permission
from app.core.permissions import Permission
from app.models.catalog import Product
from app.models.inventory import InventoryBalance
from app.models.user import User
from app.models.warehouse import Warehouse
from app.schemas.common import ERROR_RESPONSES, Page
from app.schemas.inventory import BalanceRead
from app.schemas.warehouse import WarehouseCreate, WarehouseRead, WarehouseSummary, WarehouseUpdate
from app.services.inventory_service import InventoryService
from app.services.report_service import ReportService
from app.services.warehouse_service import WarehouseService
from app.utils.pagination import PageParams, apply_sort, page_params, paginate

router = APIRouter(prefix="/warehouses", tags=["Warehouses"], responses=ERROR_RESPONSES)

Reader = Annotated[User, Depends(require_permission(Permission.WAREHOUSES_READ))]
Manager = Annotated[User, Depends(require_permission(Permission.WAREHOUSES_MANAGE))]
Pagination = Annotated[PageParams, Depends(page_params)]


@router.post("", response_model=WarehouseRead, status_code=status.HTTP_201_CREATED)
def create_warehouse(data: WarehouseCreate, user: Manager, db: DbSession) -> WarehouseRead:
    warehouse = WarehouseService(db).create(user, data)
    db.commit()
    return WarehouseRead.model_validate(warehouse)


@router.get("", response_model=Page[WarehouseRead], summary="List warehouses visible to the caller")
def list_warehouses(
    user: Reader,
    db: DbSession,
    params: Pagination,
    q: Annotated[str | None, Query(max_length=100)] = None,
    is_active: bool | None = None,
    sort: Annotated[str | None, Query(max_length=60)] = None,
) -> dict[str, Any]:
    stmt = WarehouseService(db).list_statement(user, q=q, is_active=is_active)
    stmt = apply_sort(
        stmt,
        sort,
        {"code": Warehouse.code, "name": Warehouse.name, "created_at": Warehouse.created_at},
        "code",
        Warehouse.id,
    )
    result = paginate(db, stmt, params)
    return result.as_dict([WarehouseRead.model_validate(w) for w in result.items])


@router.get("/{warehouse_id}", response_model=WarehouseRead)
def get_warehouse(warehouse_id: int, user: Reader, db: DbSession) -> WarehouseRead:
    return WarehouseRead.model_validate(WarehouseService(db).get_visible(user, warehouse_id))


@router.patch("/{warehouse_id}", response_model=WarehouseRead)
def update_warehouse(
    warehouse_id: int, data: WarehouseUpdate, user: Manager, db: DbSession
) -> WarehouseRead:
    warehouse = WarehouseService(db).update(user, warehouse_id, data)
    db.commit()
    return WarehouseRead.model_validate(warehouse)


@router.post("/{warehouse_id}/activate", response_model=WarehouseRead)
def activate_warehouse(warehouse_id: int, user: Manager, db: DbSession) -> WarehouseRead:
    warehouse = WarehouseService(db).set_active(user, warehouse_id, True)
    db.commit()
    return WarehouseRead.model_validate(warehouse)


@router.post(
    "/{warehouse_id}/deactivate",
    response_model=WarehouseRead,
    summary="Deactivate (409 while the warehouse still holds stock)",
)
def deactivate_warehouse(warehouse_id: int, user: Manager, db: DbSession) -> WarehouseRead:
    warehouse = WarehouseService(db).set_active(user, warehouse_id, False)
    db.commit()
    return WarehouseRead.model_validate(warehouse)


@router.get(
    "/{warehouse_id}/summary",
    response_model=WarehouseSummary,
    summary="Inventory overview of one warehouse",
)
def warehouse_summary(warehouse_id: int, user: Reader, db: DbSession) -> dict[str, Any]:
    warehouse = WarehouseService(db).get_visible(user, warehouse_id)
    return ReportService(db).warehouse_summaries({warehouse.id})[0]


@router.get(
    "/{warehouse_id}/inventory",
    response_model=Page[BalanceRead],
    summary="Stock held in a warehouse",
)
def warehouse_inventory(
    warehouse_id: int,
    user: Annotated[User, Depends(require_permission(Permission.INVENTORY_READ))],
    db: DbSession,
    params: Pagination,
    in_stock_only: bool = False,
    sort: Annotated[str | None, Query(max_length=60)] = None,
) -> dict[str, Any]:
    WarehouseService(db).get_visible(user, warehouse_id)
    stmt = InventoryService(db).balances_statement(
        user, product_id=None, warehouse_id=warehouse_id, only_in_stock=in_stock_only
    )
    stmt = apply_sort(
        stmt,
        sort,
        {"sku": Product.sku, "name": Product.name, "quantity": InventoryBalance.quantity},
        "sku",
        InventoryBalance.id,
    )
    result = paginate(db, stmt, params)
    return result.as_dict([BalanceRead.model_validate(b) for b in result.items])
