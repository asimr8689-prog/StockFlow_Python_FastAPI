from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, enum_check, enum_type
from app.models.catalog import Product
from app.models.enums import MovementType
from app.models.user import User
from app.models.warehouse import Warehouse


class InventoryBalance(Base):
    """Current on-hand quantity of one product in one warehouse (one row per pair)."""

    __tablename__ = "inventory_balances"
    __table_args__ = (
        sa.UniqueConstraint(
            "product_id", "warehouse_id", name="uq_inventory_balances_product_warehouse"
        ),
        sa.CheckConstraint("quantity >= 0", name="quantity_non_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        sa.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )
    warehouse_id: Mapped[int] = mapped_column(
        sa.ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    quantity: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
        nullable=False,
    )

    product: Mapped[Product] = relationship(lazy="selectin")
    warehouse: Mapped[Warehouse] = relationship(lazy="selectin")


class InventoryMovement(Base):
    """Immutable ledger entry. Every change to an InventoryBalance writes exactly one row."""

    __tablename__ = "inventory_movements"
    __table_args__ = (
        enum_check("movement_type", MovementType, "movement_type_valid"),
        sa.CheckConstraint("quantity_delta <> 0", name="quantity_delta_non_zero"),
        sa.CheckConstraint("balance_after >= 0", name="balance_after_non_negative"),
        sa.Index("ix_inventory_movements_product_created", "product_id", "created_at"),
        sa.Index("ix_inventory_movements_warehouse_created", "warehouse_id", "created_at"),
        sa.Index("ix_inventory_movements_reference", "reference_type", "reference_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        sa.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )
    warehouse_id: Mapped[int] = mapped_column(
        sa.ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    movement_type: Mapped[MovementType] = mapped_column(
        enum_type(MovementType), nullable=False, index=True
    )
    quantity_delta: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    balance_after: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    reason: Mapped[str | None] = mapped_column(sa.String(500))
    reference_type: Mapped[str | None] = mapped_column(sa.String(50))
    reference_id: Mapped[int | None] = mapped_column(sa.Integer)
    performed_by_id: Mapped[int] = mapped_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, index=True
    )

    product: Mapped[Product] = relationship(lazy="selectin")
    warehouse: Mapped[Warehouse] = relationship(lazy="selectin")
    performed_by: Mapped[User] = relationship(lazy="selectin")


class StockTransfer(Base):
    __tablename__ = "stock_transfers"
    __table_args__ = (
        sa.CheckConstraint(
            "source_warehouse_id <> destination_warehouse_id", name="distinct_warehouses"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_warehouse_id: Mapped[int] = mapped_column(
        sa.ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    destination_warehouse_id: Mapped[int] = mapped_column(
        sa.ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    notes: Mapped[str | None] = mapped_column(sa.String(500))
    performed_by_id: Mapped[int] = mapped_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False, index=True
    )

    source_warehouse: Mapped[Warehouse] = relationship(
        foreign_keys=[source_warehouse_id], lazy="selectin"
    )
    destination_warehouse: Mapped[Warehouse] = relationship(
        foreign_keys=[destination_warehouse_id], lazy="selectin"
    )
    performed_by: Mapped[User] = relationship(lazy="selectin")
    items: Mapped[list["StockTransferItem"]] = relationship(
        back_populates="transfer",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="StockTransferItem.id",
    )


class StockTransferItem(Base):
    __tablename__ = "stock_transfer_items"
    __table_args__ = (
        sa.UniqueConstraint(
            "transfer_id", "product_id", name="uq_stock_transfer_items_transfer_product"
        ),
        sa.CheckConstraint("quantity > 0", name="quantity_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    transfer_id: Mapped[int] = mapped_column(
        sa.ForeignKey("stock_transfers.id", ondelete="CASCADE"), nullable=False
    )
    product_id: Mapped[int] = mapped_column(
        sa.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    quantity: Mapped[int] = mapped_column(sa.Integer, nullable=False)

    transfer: Mapped[StockTransfer] = relationship(back_populates="items")
    product: Mapped[Product] = relationship(lazy="selectin")
