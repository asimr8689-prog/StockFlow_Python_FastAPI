"""Inventory endpoints: stock levels, stock in/out, adjustments, transfers, movement history.

Stock-level reads here are *not* cached: users acting on stock must see the live value.
"""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, status
from fastapi.responses import JSONResponse

from app.core.dependencies import DbSession, require_permission
from app.core.permissions import Permission
from app.models.catalog import Product
from app.models.enums import MovementType
from app.models.inventory import InventoryBalance, InventoryMovement, StockTransfer
from app.models.user import User
from app.models.warehouse import Warehouse
from app.schemas.common import ERROR_RESPONSES, ErrorResponse, Page
from app.schemas.inventory import (
    AvailabilityRead,
    BalanceRead,
    MovementRead,
    ProductStock,
    StockAdjustmentRequest,
    StockChangeRequest,
    StockOperationResult,
    TransferRead,
    TransferRequest,
)
from app.schemas.report import StockLevelRow
from app.services.idempotency_service import IdempotencyService
from app.services.inventory_service import InventoryService, StockResult
from app.services.report_service import ReportService
from app.services.warehouse_service import accessible_warehouse_ids, ensure_warehouse_access
from app.tasks.notifications import check_low_stock
from app.utils.pagination import (
    PageParams,
    apply_sort,
    date_range_bounds,
    page_params,
    paginate,
)

router = APIRouter(
    prefix="/inventory",
    tags=["Inventory"],
    responses={**ERROR_RESPONSES, 409: {"model": ErrorResponse, "description": "Conflict"}},
)

Reader = Annotated[User, Depends(require_permission(Permission.INVENTORY_READ))]
Mover = Annotated[User, Depends(require_permission(Permission.INVENTORY_MOVE))]
Adjuster = Annotated[User, Depends(require_permission(Permission.INVENTORY_ADJUST))]
Transferrer = Annotated[User, Depends(require_permission(Permission.INVENTORY_TRANSFER))]
Pagination = Annotated[PageParams, Depends(page_params)]
IdempotencyHeader = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        description="Optional client-generated key (e.g. a UUID). Retries with the same key "
        "return the original response instead of executing the operation again.",
    ),
]


def _stock_response(result: StockResult) -> StockOperationResult:
    return StockOperationResult(
        movement=MovementRead.model_validate(result.movement),
        balance=BalanceRead.model_validate(result.balance),
    )


def _schedule_low_stock(background: BackgroundTasks, service: InventoryService) -> None:
    if service.decreased.product_ids:
        background.add_task(check_low_stock, sorted(service.decreased.product_ids))


# --- Stock levels -------------------------------------------------------------------------


@router.get("", response_model=Page[BalanceRead], summary="List stock balances")
def list_balances(
    user: Reader,
    db: DbSession,
    params: Pagination,
    product_id: int | None = None,
    warehouse_id: int | None = None,
    in_stock_only: bool = False,
    sort: Annotated[str | None, Query(max_length=60)] = None,
) -> dict[str, Any]:
    if warehouse_id is not None:
        ensure_warehouse_access(user, warehouse_id)
    stmt = InventoryService(db).balances_statement(
        user, product_id=product_id, warehouse_id=warehouse_id, only_in_stock=in_stock_only
    )
    stmt = apply_sort(
        stmt,
        sort,
        {
            "sku": Product.sku,
            "warehouse": Warehouse.code,
            "quantity": InventoryBalance.quantity,
            "updated_at": InventoryBalance.updated_at,
        },
        "sku,warehouse",
        InventoryBalance.id,
    )
    result = paginate(db, stmt, params)
    return result.as_dict([BalanceRead.model_validate(b) for b in result.items])


@router.get(
    "/products/{product_id}",
    response_model=ProductStock,
    summary="Stock of one product across warehouses",
)
def product_stock(product_id: int, user: Reader, db: DbSession) -> dict[str, Any]:
    return InventoryService(db).product_stock(user, product_id)


@router.get(
    "/availability",
    response_model=AvailabilityRead,
    summary="Check available quantity (optionally against a requested quantity)",
)
def availability(
    user: Reader,
    db: DbSession,
    product_id: int,
    warehouse_id: int | None = None,
    quantity: Annotated[int | None, Query(gt=0, le=1_000_000)] = None,
) -> AvailabilityRead:
    available = InventoryService(db).available_quantity(user, product_id, warehouse_id)
    return AvailabilityRead(
        product_id=product_id,
        warehouse_id=warehouse_id,
        available_quantity=available,
        requested_quantity=quantity,
        is_available=None if quantity is None else available >= quantity,
    )


@router.get(
    "/low-stock",
    response_model=list[StockLevelRow],
    summary="Products at or below their reorder level (in the caller's warehouses)",
)
def low_stock(
    user: Reader,
    db: DbSession,
    warehouse_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict[str, Any]]:
    if warehouse_id is not None:
        ensure_warehouse_access(user, warehouse_id)
    return ReportService(db).stock_levels(
        kind="low",
        warehouse_id=warehouse_id,
        warehouse_ids=accessible_warehouse_ids(user),
        limit=limit,
    )


# --- Stock operations ---------------------------------------------------------------------


@router.post(
    "/stock-in",
    response_model=StockOperationResult,
    status_code=status.HTTP_201_CREATED,
    summary="Add stock (e.g. found stock, customer return)",
)
def stock_in(data: StockChangeRequest, user: Mover, db: DbSession) -> StockOperationResult:
    result = InventoryService(db).stock_in(user, data)
    response = _stock_response(result)
    db.commit()
    return response


@router.post(
    "/stock-out",
    response_model=StockOperationResult,
    status_code=status.HTTP_201_CREATED,
    summary="Remove stock (e.g. sale, consumption, damage). Never goes below zero.",
)
def stock_out(
    data: StockChangeRequest, user: Mover, db: DbSession, background: BackgroundTasks
) -> StockOperationResult:
    service = InventoryService(db)
    result = service.stock_out(user, data)
    response = _stock_response(result)
    db.commit()
    _schedule_low_stock(background, service)
    return response


@router.post(
    "/adjustments",
    response_model=StockOperationResult,
    status_code=status.HTTP_201_CREATED,
    summary="Set stock to a physically counted quantity (reason required, audited)",
)
def adjust_stock(
    data: StockAdjustmentRequest, user: Adjuster, db: DbSession, background: BackgroundTasks
) -> StockOperationResult:
    service = InventoryService(db)
    result = service.adjust(user, data)
    response = _stock_response(result)
    db.commit()
    _schedule_low_stock(background, service)
    return response


# --- Transfers ----------------------------------------------------------------------------


@router.post(
    "/transfers",
    response_model=TransferRead,
    status_code=status.HTTP_201_CREATED,
    summary="Atomically move stock between warehouses (supports Idempotency-Key)",
)
def create_transfer(
    data: TransferRequest,
    user: Transferrer,
    db: DbSession,
    background: BackgroundTasks,
    idempotency_key: IdempotencyHeader = None,
) -> Any:
    idempotency = IdempotencyService(db, user.id, idempotency_key, "POST /inventory/transfers")
    replay = idempotency.start(data.model_dump(mode="json"))
    if replay is not None:
        return replay
    service = InventoryService(db)
    transfer = service.transfer(user, data)
    body = TransferRead.model_validate(transfer).model_dump(mode="json")
    idempotency.finish(status.HTTP_201_CREATED, body)
    db.commit()
    _schedule_low_stock(background, service)
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=body)


@router.get("/transfers", response_model=Page[TransferRead])
def list_transfers(
    user: Reader,
    db: DbSession,
    params: Pagination,
    warehouse_id: int | None = None,
    product_id: int | None = None,
) -> dict[str, Any]:
    stmt = InventoryService(db).transfers_statement(
        user, warehouse_id=warehouse_id, product_id=product_id
    )
    result = paginate(
        db, stmt.order_by(StockTransfer.created_at.desc(), StockTransfer.id.desc()), params
    )
    return result.as_dict([TransferRead.model_validate(t) for t in result.items])


@router.get("/transfers/{transfer_id}", response_model=TransferRead)
def get_transfer(transfer_id: int, user: Reader, db: DbSession) -> TransferRead:
    return TransferRead.model_validate(InventoryService(db).get_transfer(user, transfer_id))


# --- Movement history ---------------------------------------------------------------------


@router.get(
    "/movements",
    response_model=Page[MovementRead],
    summary="Inventory movement ledger (filterable, newest first by default)",
)
def list_movements(
    user: Reader,
    db: DbSession,
    params: Pagination,
    product_id: int | None = None,
    warehouse_id: int | None = None,
    movement_type: MovementType | None = None,
    performed_by_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    sort: Annotated[str | None, Query(max_length=60)] = None,
) -> dict[str, Any]:
    if warehouse_id is not None:
        ensure_warehouse_access(user, warehouse_id)
    start, end = date_range_bounds(date_from, date_to)
    stmt = InventoryService(db).movements_statement(
        user,
        product_id=product_id,
        warehouse_id=warehouse_id,
        movement_type=movement_type,
        performed_by_id=performed_by_id,
        start=start,
        end=end,
    )
    stmt = apply_sort(
        stmt,
        sort,
        {"created_at": InventoryMovement.created_at, "quantity": InventoryMovement.quantity_delta},
        "-created_at",
        InventoryMovement.id.desc(),
    )
    result = paginate(db, stmt, params)
    return result.as_dict([MovementRead.model_validate(m) for m in result.items])


@router.get("/movements/{movement_id}", response_model=MovementRead)
def get_movement(movement_id: int, user: Reader, db: DbSession) -> MovementRead:
    return MovementRead.model_validate(InventoryService(db).get_movement(user, movement_id))
