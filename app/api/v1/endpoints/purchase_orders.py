from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, status
from fastapi.responses import JSONResponse

from app.core.dependencies import DbSession, require_permission
from app.core.permissions import Permission
from app.models.enums import PurchaseOrderStatus
from app.models.purchase_order import PurchaseOrder
from app.models.user import User
from app.schemas.common import ERROR_RESPONSES, ErrorResponse, Page
from app.schemas.purchase_order import (
    POCreate,
    PODecision,
    POItemIn,
    PORead,
    POReceiveRequest,
    POReject,
    POSummaryRead,
    POUpdate,
)
from app.services.idempotency_service import IdempotencyService
from app.services.purchase_order_service import PurchaseOrderService
from app.tasks.notifications import publish_purchase_order_event
from app.utils.pagination import PageParams, apply_sort, date_range_bounds, page_params, paginate

router = APIRouter(
    prefix="/purchase-orders",
    tags=["Purchase orders"],
    responses={**ERROR_RESPONSES, 409: {"model": ErrorResponse, "description": "Conflict"}},
)

Reader = Annotated[User, Depends(require_permission(Permission.PURCHASE_ORDERS_READ))]
Manager = Annotated[User, Depends(require_permission(Permission.PURCHASE_ORDERS_MANAGE))]
Approver = Annotated[User, Depends(require_permission(Permission.PURCHASE_ORDERS_APPROVE))]
Receiver = Annotated[User, Depends(require_permission(Permission.PURCHASE_ORDERS_RECEIVE))]


def _event(background: BackgroundTasks, po: PurchaseOrder, event: str, actor: User) -> None:
    background.add_task(
        publish_purchase_order_event,
        event,
        {"purchase_order_id": po.id, "po_number": po.po_number, "actor_id": actor.id},
    )


@router.post("", response_model=PORead, status_code=status.HTTP_201_CREATED)
def create_purchase_order(data: POCreate, user: Manager, db: DbSession) -> PORead:
    po = PurchaseOrderService(db).create(user, data)
    db.commit()
    return PORead.model_validate(po)


@router.get("", response_model=Page[POSummaryRead])
def list_purchase_orders(
    user: Reader,
    db: DbSession,
    params: Annotated[PageParams, Depends(page_params)],
    status_filter: Annotated[PurchaseOrderStatus | None, Query(alias="status")] = None,
    supplier_id: int | None = None,
    warehouse_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    sort: Annotated[str | None, Query(max_length=60)] = None,
) -> dict[str, Any]:
    start, end = date_range_bounds(date_from, date_to)
    stmt = PurchaseOrderService(db).list_statement(
        status=status_filter,
        supplier_id=supplier_id,
        warehouse_id=warehouse_id,
        start=start,
        end=end,
    )
    stmt = apply_sort(
        stmt,
        sort,
        {
            "created_at": PurchaseOrder.created_at,
            "po_number": PurchaseOrder.po_number,
            "expected_date": PurchaseOrder.expected_date,
            "status": PurchaseOrder.status,
        },
        "-created_at",
        PurchaseOrder.id.desc(),
    )
    result = paginate(db, stmt, params)
    return result.as_dict([POSummaryRead.model_validate(po) for po in result.items])


@router.get("/{po_id}", response_model=PORead)
def get_purchase_order(po_id: int, user: Reader, db: DbSession) -> PORead:
    return PORead.model_validate(PurchaseOrderService(db).get(po_id))


@router.patch("/{po_id}", response_model=PORead, summary="Edit a draft purchase order")
def update_purchase_order(po_id: int, data: POUpdate, user: Manager, db: DbSession) -> PORead:
    po = PurchaseOrderService(db).update_draft(user, po_id, data)
    db.commit()
    return PORead.model_validate(po)


@router.put("/{po_id}/items", response_model=PORead, summary="Add or update a line (draft only)")
def upsert_item(po_id: int, data: POItemIn, user: Manager, db: DbSession) -> PORead:
    po = PurchaseOrderService(db).upsert_item(user, po_id, data)
    db.commit()
    return PORead.model_validate(po)


@router.delete("/{po_id}/items/{item_id}", response_model=PORead, summary="Remove a draft line")
def remove_item(po_id: int, item_id: int, user: Manager, db: DbSession) -> PORead:
    po = PurchaseOrderService(db).remove_item(user, po_id, item_id)
    db.commit()
    return PORead.model_validate(po)


@router.post("/{po_id}/submit", response_model=PORead)
def submit_purchase_order(
    po_id: int, user: Manager, db: DbSession, background: BackgroundTasks
) -> PORead:
    po = PurchaseOrderService(db).submit(user, po_id)
    db.commit()
    _event(background, po, "submitted", user)
    return PORead.model_validate(po)


@router.post("/{po_id}/approve", response_model=PORead, summary="Approve (administrators)")
def approve_purchase_order(
    po_id: int,
    user: Approver,
    db: DbSession,
    background: BackgroundTasks,
    data: PODecision | None = None,
) -> PORead:
    po = PurchaseOrderService(db).approve(user, po_id, data.note if data else None)
    db.commit()
    _event(background, po, "approved", user)
    return PORead.model_validate(po)


@router.post("/{po_id}/reject", response_model=PORead, summary="Reject (administrators)")
def reject_purchase_order(
    po_id: int, data: POReject, user: Approver, db: DbSession, background: BackgroundTasks
) -> PORead:
    po = PurchaseOrderService(db).reject(user, po_id, data.reason)
    db.commit()
    _event(background, po, "rejected", user)
    return PORead.model_validate(po)


@router.post("/{po_id}/cancel", response_model=PORead)
def cancel_purchase_order(
    po_id: int,
    user: Manager,
    db: DbSession,
    background: BackgroundTasks,
    data: PODecision | None = None,
) -> PORead:
    po = PurchaseOrderService(db).cancel(user, po_id, data.note if data else None)
    db.commit()
    _event(background, po, "cancelled", user)
    return PORead.model_validate(po)


@router.post(
    "/{po_id}/receive",
    response_model=PORead,
    status_code=status.HTTP_201_CREATED,
    summary="Receive goods (partial or full). Duplicate references are rejected; "
    "supports Idempotency-Key.",
)
def receive_purchase_order(
    po_id: int,
    data: POReceiveRequest,
    user: Receiver,
    db: DbSession,
    background: BackgroundTasks,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Any:
    idempotency = IdempotencyService(
        db, user.id, idempotency_key, f"POST /purchase-orders/{po_id}/receive"
    )
    replay = idempotency.start(data.model_dump(mode="json"))
    if replay is not None:
        return replay
    po = PurchaseOrderService(db).receive(user, po_id, data)
    body = PORead.model_validate(po).model_dump(mode="json")
    idempotency.finish(status.HTTP_201_CREATED, body)
    db.commit()
    _event(background, po, po.status.value, user)
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=body)
