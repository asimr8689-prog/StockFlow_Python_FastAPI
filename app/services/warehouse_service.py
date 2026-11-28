from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, PermissionDeniedError
from app.core.permissions import has_global_warehouse_access
from app.models.inventory import InventoryBalance
from app.models.user import User
from app.models.warehouse import Warehouse
from app.repositories.base import exists, get_or_404
from app.schemas.warehouse import WarehouseCreate, WarehouseUpdate
from app.services.audit_service import diff, record_audit, snapshot
from app.utils.pagination import like_pattern

WAREHOUSE_AUDIT_FIELDS = ("code", "name", "address", "is_active")


def accessible_warehouse_ids(user: User) -> set[int] | None:
    """``None`` means *all warehouses*; staff are limited to their assignments."""
    if has_global_warehouse_access(user.role):
        return None
    return set(user.warehouse_ids)


def ensure_warehouse_access(user: User, warehouse_id: int) -> None:
    allowed = accessible_warehouse_ids(user)
    if allowed is not None and warehouse_id not in allowed:
        raise PermissionDeniedError("You are not assigned to this warehouse.")


class WarehouseService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, warehouse_id: int) -> Warehouse:
        return get_or_404(self.db, Warehouse, warehouse_id, "Warehouse")

    def get_visible(self, user: User, warehouse_id: int) -> Warehouse:
        warehouse = self.get(warehouse_id)
        ensure_warehouse_access(user, warehouse.id)
        return warehouse

    def create(self, actor: User, data: WarehouseCreate) -> Warehouse:
        if self.db.scalar(select(Warehouse.id).where(Warehouse.code == data.code)) is not None:
            raise ConflictError(f"A warehouse with code '{data.code}' already exists.")
        warehouse = Warehouse(**data.model_dump())
        self.db.add(warehouse)
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="warehouse.created",
            entity_type="warehouse",
            entity_id=warehouse.id,
            changes=snapshot(warehouse, WAREHOUSE_AUDIT_FIELDS),
        )
        return warehouse

    def update(self, actor: User, warehouse_id: int, data: WarehouseUpdate) -> Warehouse:
        warehouse = self.get(warehouse_id)
        before = snapshot(warehouse, WAREHOUSE_AUDIT_FIELDS)
        for key, value in data.model_dump(exclude_unset=True).items():
            if key == "name" and value is None:
                continue
            setattr(warehouse, key, value)
        self.db.flush()
        changes = diff(before, snapshot(warehouse, WAREHOUSE_AUDIT_FIELDS))
        if changes:
            record_audit(
                self.db,
                actor=actor,
                action="warehouse.updated",
                entity_type="warehouse",
                entity_id=warehouse.id,
                changes=changes,
            )
        return warehouse

    def set_active(self, actor: User, warehouse_id: int, active: bool) -> Warehouse:
        warehouse = self.get(warehouse_id)
        if warehouse.is_active == active:
            return warehouse
        if not active and exists(
            self.db,
            select(InventoryBalance.id).where(
                InventoryBalance.warehouse_id == warehouse.id, InventoryBalance.quantity > 0
            ),
        ):
            raise ConflictError(
                "Warehouse still holds stock. Transfer or adjust it to zero before deactivating."
            )
        warehouse.is_active = active
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="warehouse.activated" if active else "warehouse.deactivated",
            entity_type="warehouse",
            entity_id=warehouse.id,
            changes={"is_active": {"from": not active, "to": active}},
        )
        return warehouse

    def list_statement(
        self, user: User, *, q: str | None, is_active: bool | None
    ) -> Select[tuple[Warehouse]]:
        stmt = select(Warehouse)
        allowed = accessible_warehouse_ids(user)
        if allowed is not None:
            stmt = stmt.where(Warehouse.id.in_(allowed or {-1}))
        if q:
            pattern = like_pattern(q)
            stmt = stmt.where(
                or_(
                    Warehouse.name.ilike(pattern, escape="\\"),
                    Warehouse.code.ilike(pattern, escape="\\"),
                )
            )
        if is_active is not None:
            stmt = stmt.where(Warehouse.is_active.is_(is_active))
        return stmt
