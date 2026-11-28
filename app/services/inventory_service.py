"""Inventory: the most critical module.

Correctness rules enforced here
-------------------------------
1. Every quantity change goes through ``_apply_movement`` which updates the balance row
   *and* writes an immutable ``InventoryMovement`` in the same transaction.
2. Balance rows are locked with ``SELECT ... FOR UPDATE`` before being read for a change,
   so concurrent requests on the same product/warehouse are serialised by PostgreSQL and
   cannot oversell.
3. Multi-row operations (transfers, purchase receipts) lock all affected rows up front in a
   deterministic order (product_id, warehouse_id), which prevents deadlocks between two
   transfers moving stock in opposite directions.
4. Negative stock is rejected in code (clear error) *and* by a CHECK constraint (last line of
   defence).
5. Services never commit; the endpoint commits once everything succeeded. Any exception
   rolls back the whole unit of work, so a failed transfer leaves no partial changes.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.cache import INVENTORY_NAMESPACE, bump_namespace
from app.core.exceptions import (
    BusinessRuleError,
    InsufficientStockError,
    NotFoundError,
)
from app.db.session import run_after_commit
from app.models.catalog import Product
from app.models.enums import MovementType
from app.models.inventory import (
    InventoryBalance,
    InventoryMovement,
    StockTransfer,
    StockTransferItem,
)
from app.models.user import User
from app.models.warehouse import Warehouse
from app.repositories.base import get_or_404
from app.schemas.inventory import (
    StockAdjustmentRequest,
    StockChangeRequest,
    TransferRequest,
)
from app.services.audit_service import record_audit
from app.services.warehouse_service import accessible_warehouse_ids, ensure_warehouse_access


@dataclass
class StockResult:
    movement: InventoryMovement
    balance: InventoryBalance


@dataclass
class TouchedProducts:
    """Products whose stock decreased in this unit of work (for low-stock checks)."""

    product_ids: set[int] = field(default_factory=set)


class InventoryService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.decreased = TouchedProducts()
        self._invalidation_registered = False

    # --- lookups -------------------------------------------------------------------------

    def _active_product(self, product_id: int) -> Product:
        product = self.db.get(Product, product_id)
        if product is None:
            raise NotFoundError(f"Product {product_id} was not found.")
        if not product.is_active:
            raise BusinessRuleError(f"Product {product.sku} is archived and cannot be moved.")
        return product

    def _active_warehouse(self, warehouse_id: int) -> Warehouse:
        warehouse = self.db.get(Warehouse, warehouse_id)
        if warehouse is None:
            raise NotFoundError(f"Warehouse {warehouse_id} was not found.")
        if not warehouse.is_active:
            raise BusinessRuleError(f"Warehouse {warehouse.code} is inactive.")
        return warehouse

    # --- locking primitives --------------------------------------------------------------

    def _lock_balance(self, product_id: int, warehouse_id: int) -> InventoryBalance:
        """Return the balance row for (product, warehouse) locked FOR UPDATE, creating it
        with quantity 0 if it does not exist yet (race-free via ON CONFLICT DO NOTHING)."""
        self.db.execute(
            pg_insert(InventoryBalance)
            .values(product_id=product_id, warehouse_id=warehouse_id, quantity=0)
            .on_conflict_do_nothing(constraint="uq_inventory_balances_product_warehouse")
        )
        stmt = (
            select(InventoryBalance)
            .where(
                InventoryBalance.product_id == product_id,
                InventoryBalance.warehouse_id == warehouse_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self.db.scalars(stmt).one()

    def _lock_balances(self, keys: Iterable[tuple[int, int]]) -> None:
        for product_id, warehouse_id in sorted(set(keys)):
            self._lock_balance(product_id, warehouse_id)

    def _register_invalidation(self) -> None:
        if not self._invalidation_registered:
            run_after_commit(self.db, lambda: bump_namespace(INVENTORY_NAMESPACE))
            self._invalidation_registered = True

    def apply_movement(
        self,
        *,
        product: Product,
        warehouse: Warehouse,
        delta: int,
        movement_type: MovementType,
        user: User,
        reason: str | None,
        reference_type: str | None = None,
        reference_id: int | None = None,
    ) -> StockResult:
        """Change stock by ``delta`` and record the movement. Caller owns the transaction."""
        if delta == 0:
            raise BusinessRuleError("Quantity change must not be zero.")
        balance = self._lock_balance(product.id, warehouse.id)
        new_quantity = balance.quantity + delta
        if new_quantity < 0:
            raise InsufficientStockError(
                f"Insufficient stock for {product.sku} in warehouse {warehouse.code}: "
                f"available {balance.quantity}, requested {-delta}.",
                details={
                    "product_id": product.id,
                    "warehouse_id": warehouse.id,
                    "available": balance.quantity,
                    "requested": -delta,
                },
            )
        balance.quantity = new_quantity
        movement = InventoryMovement(
            product_id=product.id,
            warehouse_id=warehouse.id,
            movement_type=movement_type,
            quantity_delta=delta,
            balance_after=new_quantity,
            reason=reason,
            reference_type=reference_type,
            reference_id=reference_id,
            performed_by_id=user.id,
        )
        self.db.add(movement)
        self.db.flush()
        if delta < 0:
            self.decreased.product_ids.add(product.id)
        self._register_invalidation()
        return StockResult(movement=movement, balance=balance)

    # --- public operations ---------------------------------------------------------------

    def stock_in(self, user: User, data: StockChangeRequest) -> StockResult:
        ensure_warehouse_access(user, data.warehouse_id)
        product = self._active_product(data.product_id)
        warehouse = self._active_warehouse(data.warehouse_id)
        return self.apply_movement(
            product=product,
            warehouse=warehouse,
            delta=data.quantity,
            movement_type=MovementType.STOCK_IN,
            user=user,
            reason=data.reason,
        )

    def stock_out(self, user: User, data: StockChangeRequest) -> StockResult:
        ensure_warehouse_access(user, data.warehouse_id)
        product = self._active_product(data.product_id)
        warehouse = self._active_warehouse(data.warehouse_id)
        return self.apply_movement(
            product=product,
            warehouse=warehouse,
            delta=-data.quantity,
            movement_type=MovementType.STOCK_OUT,
            user=user,
            reason=data.reason,
        )

    def adjust(self, user: User, data: StockAdjustmentRequest) -> StockResult:
        product = self._active_product(data.product_id)
        warehouse = self._active_warehouse(data.warehouse_id)
        balance = self._lock_balance(product.id, warehouse.id)
        previous = balance.quantity
        delta = data.counted_quantity - previous
        if delta == 0:
            raise BusinessRuleError(
                "Counted quantity equals the current balance; no adjustment is needed."
            )
        result = self.apply_movement(
            product=product,
            warehouse=warehouse,
            delta=delta,
            movement_type=MovementType.ADJUSTMENT,
            user=user,
            reason=data.reason,
        )
        record_audit(
            self.db,
            actor=user,
            action="inventory.adjusted",
            entity_type="inventory_balance",
            entity_id=result.balance.id,
            changes={
                "product_id": product.id,
                "warehouse_id": warehouse.id,
                "quantity": {"from": previous, "to": data.counted_quantity},
                "reason": data.reason,
                "movement_id": result.movement.id,
            },
        )
        return result

    def transfer(self, user: User, data: TransferRequest) -> StockTransfer:
        if data.source_warehouse_id == data.destination_warehouse_id:
            raise BusinessRuleError("Source and destination warehouses must differ.")
        source = self._active_warehouse(data.source_warehouse_id)
        destination = self._active_warehouse(data.destination_warehouse_id)
        products = {item.product_id: self._active_product(item.product_id) for item in data.items}

        # Lock every affected row in a deterministic order before changing anything.
        self._lock_balances(
            [(pid, source.id) for pid in products] + [(pid, destination.id) for pid in products]
        )

        transfer = StockTransfer(
            source_warehouse_id=source.id,
            destination_warehouse_id=destination.id,
            notes=data.notes,
            performed_by_id=user.id,
        )
        self.db.add(transfer)
        self.db.flush()

        reason = f"Transfer #{transfer.id} {source.code} -> {destination.code}"
        for item in data.items:
            product = products[item.product_id]
            # If this raises (e.g. insufficient stock) the whole transfer rolls back.
            self.apply_movement(
                product=product,
                warehouse=source,
                delta=-item.quantity,
                movement_type=MovementType.TRANSFER_OUT,
                user=user,
                reason=reason,
                reference_type="stock_transfer",
                reference_id=transfer.id,
            )
            self.apply_movement(
                product=product,
                warehouse=destination,
                delta=item.quantity,
                movement_type=MovementType.TRANSFER_IN,
                user=user,
                reason=reason,
                reference_type="stock_transfer",
                reference_id=transfer.id,
            )
            self.db.add(
                StockTransferItem(
                    transfer_id=transfer.id, product_id=product.id, quantity=item.quantity
                )
            )
        self.db.flush()
        self.db.refresh(transfer)
        record_audit(
            self.db,
            actor=user,
            action="inventory.transferred",
            entity_type="stock_transfer",
            entity_id=transfer.id,
            changes={
                "source_warehouse_id": source.id,
                "destination_warehouse_id": destination.id,
                "items": [item.model_dump() for item in data.items],
            },
        )
        return transfer

    # --- queries -------------------------------------------------------------------------

    def get_transfer(self, user: User, transfer_id: int) -> StockTransfer:
        transfer = get_or_404(self.db, StockTransfer, transfer_id, "Transfer")
        allowed = accessible_warehouse_ids(user)
        if allowed is not None and not (
            {transfer.source_warehouse_id, transfer.destination_warehouse_id} & allowed
        ):
            raise NotFoundError(f"Transfer {transfer_id} was not found.")
        return transfer

    def transfers_statement(
        self, user: User, *, warehouse_id: int | None, product_id: int | None
    ) -> Select[tuple[StockTransfer]]:
        stmt = select(StockTransfer)
        allowed = accessible_warehouse_ids(user)
        if allowed is not None:
            ids = allowed or {-1}
            stmt = stmt.where(
                StockTransfer.source_warehouse_id.in_(ids)
                | StockTransfer.destination_warehouse_id.in_(ids)
            )
        if warehouse_id is not None:
            stmt = stmt.where(
                (StockTransfer.source_warehouse_id == warehouse_id)
                | (StockTransfer.destination_warehouse_id == warehouse_id)
            )
        if product_id is not None:
            stmt = stmt.where(
                StockTransfer.id.in_(
                    select(StockTransferItem.transfer_id).where(
                        StockTransferItem.product_id == product_id
                    )
                )
            )
        return stmt

    def balances_statement(
        self,
        user: User,
        *,
        product_id: int | None,
        warehouse_id: int | None,
        only_in_stock: bool,
    ) -> Select[tuple[InventoryBalance]]:
        stmt = (
            select(InventoryBalance)
            .join(Product, Product.id == InventoryBalance.product_id)
            .join(Warehouse, Warehouse.id == InventoryBalance.warehouse_id)
        )
        allowed = accessible_warehouse_ids(user)
        if allowed is not None:
            stmt = stmt.where(InventoryBalance.warehouse_id.in_(allowed or {-1}))
        if product_id is not None:
            stmt = stmt.where(InventoryBalance.product_id == product_id)
        if warehouse_id is not None:
            stmt = stmt.where(InventoryBalance.warehouse_id == warehouse_id)
        if only_in_stock:
            stmt = stmt.where(InventoryBalance.quantity > 0)
        return stmt

    def movements_statement(
        self,
        user: User,
        *,
        product_id: int | None,
        warehouse_id: int | None,
        movement_type: MovementType | None,
        performed_by_id: int | None,
        start: object | None,
        end: object | None,
    ) -> Select[tuple[InventoryMovement]]:
        stmt = select(InventoryMovement)
        allowed = accessible_warehouse_ids(user)
        if allowed is not None:
            stmt = stmt.where(InventoryMovement.warehouse_id.in_(allowed or {-1}))
        if product_id is not None:
            stmt = stmt.where(InventoryMovement.product_id == product_id)
        if warehouse_id is not None:
            stmt = stmt.where(InventoryMovement.warehouse_id == warehouse_id)
        if movement_type is not None:
            stmt = stmt.where(InventoryMovement.movement_type == movement_type)
        if performed_by_id is not None:
            stmt = stmt.where(InventoryMovement.performed_by_id == performed_by_id)
        if start is not None:
            stmt = stmt.where(InventoryMovement.created_at >= start)
        if end is not None:
            stmt = stmt.where(InventoryMovement.created_at < end)
        return stmt

    def get_movement(self, user: User, movement_id: int) -> InventoryMovement:
        movement = get_or_404(self.db, InventoryMovement, movement_id, "Movement")
        allowed = accessible_warehouse_ids(user)
        if allowed is not None and movement.warehouse_id not in allowed:
            raise NotFoundError(f"Movement {movement_id} was not found.")
        return movement

    def product_stock(self, user: User, product_id: int) -> dict[str, object]:
        product = get_or_404(self.db, Product, product_id, "Product")
        stmt = (
            select(Warehouse.id, Warehouse.code, Warehouse.name, InventoryBalance.quantity)
            .select_from(Warehouse)
            .join(InventoryBalance, InventoryBalance.warehouse_id == Warehouse.id)
            .where(InventoryBalance.product_id == product.id)
            .order_by(Warehouse.code)
        )
        allowed = accessible_warehouse_ids(user)
        if allowed is not None:
            stmt = stmt.where(Warehouse.id.in_(allowed or {-1}))
        rows = self.db.execute(stmt).all()
        total = sum(int(row.quantity) for row in rows)
        return {
            "product_id": product.id,
            "sku": product.sku,
            "name": product.name,
            "reorder_level": product.reorder_level,
            "total_quantity": total,
            "is_low_stock": total <= product.reorder_level,
            "warehouses": [
                {
                    "warehouse_id": row.id,
                    "warehouse_code": row.code,
                    "warehouse_name": row.name,
                    "quantity": int(row.quantity),
                }
                for row in rows
            ],
        }

    def available_quantity(self, user: User, product_id: int, warehouse_id: int | None) -> int:
        get_or_404(self.db, Product, product_id, "Product")
        stmt = select(func.coalesce(func.sum(InventoryBalance.quantity), 0)).where(
            InventoryBalance.product_id == product_id
        )
        if warehouse_id is not None:
            ensure_warehouse_access(user, warehouse_id)
            get_or_404(self.db, Warehouse, warehouse_id, "Warehouse")
            stmt = stmt.where(InventoryBalance.warehouse_id == warehouse_id)
        else:
            allowed = accessible_warehouse_ids(user)
            if allowed is not None:
                stmt = stmt.where(InventoryBalance.warehouse_id.in_(allowed or {-1}))
        return int(self.db.scalar(stmt) or 0)
