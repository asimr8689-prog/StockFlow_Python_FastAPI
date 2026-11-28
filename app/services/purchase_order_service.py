"""Purchase orders and their lifecycle.

    draft -> submitted -> approved -> partially_received -> received
      |          |            |
      +----------+------------+--> cancelled      submitted --> rejected

Receiving goods books stock through ``InventoryService.apply_movement`` (movement type
``purchase_receipt``), so purchase receipts are part of the same audited stock ledger.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    BusinessRuleError,
    ConflictError,
    InvalidStateTransitionError,
    NotFoundError,
)
from app.models.catalog import Product, Supplier
from app.models.enums import MovementType, PurchaseOrderStatus
from app.models.purchase_order import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderReceipt,
    PurchaseOrderReceiptItem,
)
from app.models.user import User
from app.models.warehouse import Warehouse
from app.repositories.base import get_for_update_or_404, get_or_404
from app.schemas.purchase_order import POCreate, POItemIn, POReceiveRequest, POUpdate
from app.services.audit_service import record_audit
from app.services.inventory_service import InventoryService

S = PurchaseOrderStatus

ALLOWED_TRANSITIONS: dict[PurchaseOrderStatus, frozenset[PurchaseOrderStatus]] = {
    S.DRAFT: frozenset({S.SUBMITTED, S.CANCELLED}),
    S.SUBMITTED: frozenset({S.APPROVED, S.REJECTED, S.CANCELLED}),
    S.APPROVED: frozenset({S.PARTIALLY_RECEIVED, S.RECEIVED, S.CANCELLED}),
    S.PARTIALLY_RECEIVED: frozenset({S.PARTIALLY_RECEIVED, S.RECEIVED}),
    S.RECEIVED: frozenset(),
    S.REJECTED: frozenset(),
    S.CANCELLED: frozenset(),
}


def ensure_transition(current: PurchaseOrderStatus, target: PurchaseOrderStatus) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidStateTransitionError(
            f"Cannot change purchase order from '{current.value}' to '{target.value}'.",
            details={"current_status": current.value, "requested_status": target.value},
        )


def _now() -> datetime:
    return datetime.now(UTC)


class PurchaseOrderService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.inventory = InventoryService(db)

    # --- helpers -------------------------------------------------------------------------

    def _active_supplier(self, supplier_id: int) -> Supplier:
        supplier = get_or_404(self.db, Supplier, supplier_id, "Supplier")
        if not supplier.is_active:
            raise BusinessRuleError(f"Supplier {supplier.code} is archived.")
        return supplier

    def _active_warehouse(self, warehouse_id: int) -> Warehouse:
        warehouse = get_or_404(self.db, Warehouse, warehouse_id, "Warehouse")
        if not warehouse.is_active:
            raise BusinessRuleError(f"Warehouse {warehouse.code} is inactive.")
        return warehouse

    def _build_items(self, items: list[POItemIn]) -> list[PurchaseOrderItem]:
        built: list[PurchaseOrderItem] = []
        for item in items:
            product = self.db.get(Product, item.product_id)
            if product is None:
                raise NotFoundError(f"Product {item.product_id} was not found.")
            if not product.is_active:
                raise BusinessRuleError(f"Product {product.sku} is archived.")
            built.append(
                PurchaseOrderItem(
                    product_id=product.id,
                    quantity_ordered=item.quantity,
                    quantity_received=0,
                    unit_cost=item.unit_cost,
                )
            )
        return built

    def _set_status(
        self, po: PurchaseOrder, target: PurchaseOrderStatus, actor: User, **extra: Any
    ) -> None:
        previous = po.status
        ensure_transition(previous, target)
        po.status = target
        record_audit(
            self.db,
            actor=actor,
            action=f"purchase_order.{target.value}",
            entity_type="purchase_order",
            entity_id=po.id,
            changes={"status": {"from": previous, "to": target}, **extra},
        )

    def get(self, po_id: int) -> PurchaseOrder:
        return get_or_404(self.db, PurchaseOrder, po_id, "Purchase order")

    def _lock(self, po_id: int) -> PurchaseOrder:
        return get_for_update_or_404(self.db, PurchaseOrder, po_id, "Purchase order")

    # --- commands ------------------------------------------------------------------------

    def create(self, actor: User, data: POCreate) -> PurchaseOrder:
        self._active_supplier(data.supplier_id)
        self._active_warehouse(data.warehouse_id)
        po = PurchaseOrder(
            supplier_id=data.supplier_id,
            warehouse_id=data.warehouse_id,
            expected_date=data.expected_date,
            notes=data.notes,
            status=S.DRAFT,
            created_by_id=actor.id,
        )
        po.items = self._build_items(data.items)
        self.db.add(po)
        self.db.flush()
        po.po_number = f"PO-{po.id:06d}"
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="purchase_order.created",
            entity_type="purchase_order",
            entity_id=po.id,
            changes={
                "po_number": po.po_number,
                "supplier_id": po.supplier_id,
                "warehouse_id": po.warehouse_id,
                "items": [item.model_dump() for item in data.items],
            },
        )
        return po

    def update_draft(self, actor: User, po_id: int, data: POUpdate) -> PurchaseOrder:
        po = self._lock(po_id)
        if po.status != S.DRAFT:
            raise InvalidStateTransitionError("Only draft purchase orders can be edited.")
        values = data.model_dump(exclude_unset=True)
        if values.get("supplier_id") is not None:
            self._active_supplier(values["supplier_id"])
            po.supplier_id = values["supplier_id"]
        if values.get("warehouse_id") is not None:
            self._active_warehouse(values["warehouse_id"])
            po.warehouse_id = values["warehouse_id"]
        if "expected_date" in values:
            po.expected_date = values["expected_date"]
        if "notes" in values:
            po.notes = values["notes"]
        if data.items is not None:
            po.items.clear()
            self.db.flush()  # delete old lines before inserting replacements (unique key)
            po.items.extend(self._build_items(data.items))
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="purchase_order.updated",
            entity_type="purchase_order",
            entity_id=po.id,
            changes=data.model_dump(exclude_unset=True, mode="json"),
        )
        self.db.expire(po, ["supplier", "warehouse"])
        return po

    def upsert_item(self, actor: User, po_id: int, data: POItemIn) -> PurchaseOrder:
        po = self._lock(po_id)
        if po.status != S.DRAFT:
            raise InvalidStateTransitionError("Items can only be changed on draft orders.")
        existing = next((i for i in po.items if i.product_id == data.product_id), None)
        if existing is None:
            po.items.extend(self._build_items([data]))
        else:
            existing.quantity_ordered = data.quantity
            existing.unit_cost = data.unit_cost
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="purchase_order.item_saved",
            entity_type="purchase_order",
            entity_id=po.id,
            changes=data.model_dump(mode="json"),
        )
        return po

    def remove_item(self, actor: User, po_id: int, item_id: int) -> PurchaseOrder:
        po = self._lock(po_id)
        if po.status != S.DRAFT:
            raise InvalidStateTransitionError("Items can only be changed on draft orders.")
        item = next((i for i in po.items if i.id == item_id), None)
        if item is None:
            raise NotFoundError(f"Item {item_id} is not part of this purchase order.")
        po.items.remove(item)
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="purchase_order.item_removed",
            entity_type="purchase_order",
            entity_id=po.id,
            changes={"item_id": item_id, "product_id": item.product_id},
        )
        return po

    def submit(self, actor: User, po_id: int) -> PurchaseOrder:
        po = self._lock(po_id)
        if po.status == S.DRAFT and not po.items:
            raise BusinessRuleError("A purchase order needs at least one item to be submitted.")
        self._set_status(po, S.SUBMITTED, actor)
        po.submitted_at = _now()
        self.db.flush()
        return po

    def approve(self, actor: User, po_id: int, note: str | None) -> PurchaseOrder:
        po = self._lock(po_id)
        self._set_status(po, S.APPROVED, actor, note=note)
        po.decided_by_id = actor.id
        po.decided_at = _now()
        po.decision_note = note
        self.db.flush()
        self.db.expire(po, ["decided_by"])
        return po

    def reject(self, actor: User, po_id: int, reason: str) -> PurchaseOrder:
        po = self._lock(po_id)
        self._set_status(po, S.REJECTED, actor, reason=reason)
        po.decided_by_id = actor.id
        po.decided_at = _now()
        po.decision_note = reason
        self.db.flush()
        self.db.expire(po, ["decided_by"])
        return po

    def cancel(self, actor: User, po_id: int, reason: str | None) -> PurchaseOrder:
        po = self._lock(po_id)
        if any(item.quantity_received > 0 for item in po.items):
            raise InvalidStateTransitionError(
                "Goods have already been received; the order can no longer be cancelled."
            )
        self._set_status(po, S.CANCELLED, actor, reason=reason)
        po.cancelled_at = _now()
        if reason:
            po.decision_note = reason
        self.db.flush()
        return po

    def receive(self, actor: User, po_id: int, data: POReceiveRequest) -> PurchaseOrder:
        """Book a (possibly partial) delivery. The order row is locked for the whole
        operation, so two simultaneous receipts are processed one after the other."""
        po = self._lock(po_id)
        if po.status not in (S.APPROVED, S.PARTIALLY_RECEIVED):
            raise InvalidStateTransitionError(
                f"Goods can only be received for approved orders (current: {po.status.value})."
            )
        duplicate = self.db.scalar(
            select(PurchaseOrderReceipt.id).where(
                PurchaseOrderReceipt.purchase_order_id == po.id,
                PurchaseOrderReceipt.reference == data.reference,
            )
        )
        if duplicate is not None:
            raise ConflictError(
                f"Receipt '{data.reference}' has already been recorded for this order.",
                details={"receipt_id": duplicate},
            )

        items_by_id = {item.id: item for item in po.items}
        for line in data.items:
            item = items_by_id.get(line.item_id)
            if item is None:
                raise NotFoundError(f"Item {line.item_id} is not part of this purchase order.")
            if line.quantity > item.quantity_outstanding:
                raise BusinessRuleError(
                    f"Cannot receive {line.quantity} of {item.product.sku}: only "
                    f"{item.quantity_outstanding} outstanding.",
                    details={
                        "item_id": item.id,
                        "outstanding": item.quantity_outstanding,
                        "requested": line.quantity,
                    },
                )

        warehouse = self._active_warehouse(po.warehouse_id)
        receipt = PurchaseOrderReceipt(
            purchase_order_id=po.id,
            reference=data.reference,
            notes=data.notes,
            received_by_id=actor.id,
        )
        self.db.add(receipt)
        self.db.flush()

        # Lock all destination balance rows in deterministic order first.
        self.inventory._lock_balances(
            [(items_by_id[line.item_id].product_id, warehouse.id) for line in data.items]
        )
        for line in data.items:
            item = items_by_id[line.item_id]
            self.inventory.apply_movement(
                product=item.product,
                warehouse=warehouse,
                delta=line.quantity,
                movement_type=MovementType.PURCHASE_RECEIPT,
                user=actor,
                reason=f"{po.po_number} receipt {data.reference}",
                reference_type="purchase_order_receipt",
                reference_id=receipt.id,
            )
            item.quantity_received += line.quantity
            self.db.add(
                PurchaseOrderReceiptItem(
                    receipt_id=receipt.id, purchase_order_item_id=item.id, quantity=line.quantity
                )
            )

        fully_received = all(item.quantity_outstanding == 0 for item in po.items)
        target = S.RECEIVED if fully_received else S.PARTIALLY_RECEIVED
        self._set_status(
            po,
            target,
            actor,
            receipt_reference=data.reference,
            lines=[line.model_dump() for line in data.items],
        )
        if fully_received:
            po.received_at = _now()
        self.db.flush()
        self.db.expire(po, ["receipts"])
        return po

    # --- queries -------------------------------------------------------------------------

    def list_statement(
        self,
        *,
        status: PurchaseOrderStatus | None,
        supplier_id: int | None,
        warehouse_id: int | None,
        start: datetime | None,
        end: datetime | None,
    ) -> Select[tuple[PurchaseOrder]]:
        stmt = select(PurchaseOrder)
        if status is not None:
            stmt = stmt.where(PurchaseOrder.status == status)
        if supplier_id is not None:
            stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
        if warehouse_id is not None:
            stmt = stmt.where(PurchaseOrder.warehouse_id == warehouse_id)
        if start is not None:
            stmt = stmt.where(PurchaseOrder.created_at >= start)
        if end is not None:
            stmt = stmt.where(PurchaseOrder.created_at < end)
        return stmt
