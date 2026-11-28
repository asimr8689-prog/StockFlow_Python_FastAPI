from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.core.dependencies import DbSession, require_permission
from app.core.permissions import Permission
from app.models.audit import AuditLog
from app.models.inventory import InventoryMovement
from app.models.user import User
from app.schemas.common import ERROR_RESPONSES, Page
from app.schemas.inventory import MovementRead
from app.schemas.report import (
    AuditLogRead,
    InventoryOverview,
    MovementSummary,
    PurchaseOrderSummary,
    StockLevelRow,
    ValuationReport,
)
from app.schemas.warehouse import WarehouseSummary
from app.services.report_service import ReportService
from app.utils.pagination import PageParams, date_range_bounds, page_params, paginate

router = APIRouter(prefix="/reports", tags=["Reports"], responses=ERROR_RESPONSES)
Analyst = Annotated[User, Depends(require_permission(Permission.REPORTS_READ))]


@router.get(
    "/overview",
    response_model=InventoryOverview,
    summary="Totals: products, warehouses, suppliers, quantity, valuation, low/out of stock",
)
def overview(user: Analyst, db: DbSession) -> dict[str, Any]:
    return ReportService(db).overview()


@router.get("/low-stock", response_model=list[StockLevelRow])
def low_stock(
    user: Analyst,
    db: DbSession,
    warehouse_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict[str, Any]]:
    return ReportService(db).stock_levels(kind="low", warehouse_id=warehouse_id, limit=limit)


@router.get("/out-of-stock", response_model=list[StockLevelRow])
def out_of_stock(
    user: Analyst,
    db: DbSession,
    warehouse_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict[str, Any]]:
    return ReportService(db).stock_levels(kind="out", warehouse_id=warehouse_id, limit=limit)


@router.get(
    "/valuation",
    response_model=ValuationReport,
    summary="Stock valuation at cost price, per warehouse and total",
)
def valuation(user: Analyst, db: DbSession) -> dict[str, Any]:
    return ReportService(db).valuation()


@router.get("/warehouses", response_model=list[WarehouseSummary])
def warehouse_summaries(user: Analyst, db: DbSession) -> list[dict[str, Any]]:
    return ReportService(db).warehouse_summaries()


@router.get("/movements/summary", response_model=MovementSummary)
def movement_summary(
    user: Analyst,
    db: DbSession,
    date_from: date | None = None,
    date_to: date | None = None,
    warehouse_id: int | None = None,
    product_id: int | None = None,
) -> dict[str, Any]:
    return ReportService(db).movement_summary(
        date_from=date_from, date_to=date_to, warehouse_id=warehouse_id, product_id=product_id
    )


@router.get("/movements/recent", response_model=list[MovementRead])
def recent_movements(
    user: Analyst,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[MovementRead]:
    rows = db.scalars(
        select(InventoryMovement)
        .order_by(InventoryMovement.created_at.desc(), InventoryMovement.id.desc())
        .limit(limit)
    ).all()
    return [MovementRead.model_validate(m) for m in rows]


@router.get("/purchase-orders", response_model=PurchaseOrderSummary)
def purchase_order_summary(
    user: Analyst,
    db: DbSession,
    date_from: date | None = None,
    date_to: date | None = None,
    supplier_id: int | None = None,
) -> dict[str, Any]:
    return ReportService(db).purchase_order_summary(
        date_from=date_from, date_to=date_to, supplier_id=supplier_id
    )


# --- Audit logs ---------------------------------------------------------------------------

audit_router = APIRouter(prefix="/audit-logs", tags=["Audit logs"], responses=ERROR_RESPONSES)
Auditor = Annotated[User, Depends(require_permission(Permission.AUDIT_LOGS_READ))]


@audit_router.get("", response_model=Page[AuditLogRead], summary="Audit trail (administrators)")
def list_audit_logs(
    user: Auditor,
    db: DbSession,
    params: Annotated[PageParams, Depends(page_params)],
    actor_id: int | None = None,
    action: Annotated[str | None, Query(max_length=100)] = None,
    entity_type: Annotated[str | None, Query(max_length=50)] = None,
    entity_id: Annotated[str | None, Query(max_length=64)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict[str, Any]:
    start, end = date_range_bounds(date_from, date_to)
    stmt = select(AuditLog)
    if actor_id is not None:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if start is not None:
        stmt = stmt.where(AuditLog.created_at >= start)
    if end is not None:
        stmt = stmt.where(AuditLog.created_at < end)
    stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    result = paginate(db, stmt, params)
    return result.as_dict([AuditLogRead.model_validate(a) for a in result.items])
