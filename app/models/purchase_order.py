from datetime import date, datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, enum_check, enum_type
from app.models.catalog import MONEY, Product, Supplier
from app.models.enums import PurchaseOrderStatus
from app.models.user import User
from app.models.warehouse import Warehouse


class PurchaseOrder(TimestampMixin, Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        sa.UniqueConstraint("po_number", name="uq_purchase_orders_po_number"),
        enum_check("status", PurchaseOrderStatus, "status_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Filled in right after insert (PO-000123); nullable only for that brief moment.
    po_number: Mapped[str | None] = mapped_column(sa.String(32))
    supplier_id: Mapped[int] = mapped_column(
        sa.ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    warehouse_id: Mapped[int] = mapped_column(
        sa.ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    status: Mapped[PurchaseOrderStatus] = mapped_column(
        enum_type(PurchaseOrderStatus),
        nullable=False,
        default=PurchaseOrderStatus.DRAFT,
        index=True,
    )
    expected_date: Mapped[date | None] = mapped_column(sa.Date)
    notes: Mapped[str | None] = mapped_column(sa.Text)
    created_by_id: Mapped[int] = mapped_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    submitted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    decided_by_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT")
    )
    decided_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(sa.String(500))
    cancelled_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))

    supplier: Mapped[Supplier] = relationship(lazy="selectin")
    warehouse: Mapped[Warehouse] = relationship(lazy="selectin")
    created_by: Mapped[User] = relationship(foreign_keys=[created_by_id], lazy="selectin")
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id], lazy="selectin")
    items: Mapped[list["PurchaseOrderItem"]] = relationship(
        back_populates="purchase_order",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="PurchaseOrderItem.id",
    )
    receipts: Mapped[list["PurchaseOrderReceipt"]] = relationship(
        back_populates="purchase_order",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="PurchaseOrderReceipt.id",
    )

    @property
    def total_amount(self) -> Decimal:
        return sum((item.line_total for item in self.items), Decimal("0.00"))


class PurchaseOrderItem(Base):
    __tablename__ = "purchase_order_items"
    __table_args__ = (
        sa.UniqueConstraint(
            "purchase_order_id", "product_id", name="uq_purchase_order_items_order_product"
        ),
        sa.CheckConstraint("quantity_ordered > 0", name="quantity_ordered_positive"),
        sa.CheckConstraint("quantity_received >= 0", name="quantity_received_non_negative"),
        sa.CheckConstraint(
            "quantity_received <= quantity_ordered", name="received_not_above_ordered"
        ),
        sa.CheckConstraint("unit_cost >= 0", name="unit_cost_non_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(
        sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False
    )
    product_id: Mapped[int] = mapped_column(
        sa.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    quantity_ordered: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    quantity_received: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )
    unit_cost: Mapped[Decimal] = mapped_column(MONEY, nullable=False)

    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="items")
    product: Mapped[Product] = relationship(lazy="selectin")

    @property
    def quantity_outstanding(self) -> int:
        return self.quantity_ordered - self.quantity_received

    @property
    def line_total(self) -> Decimal:
        return (Decimal(self.quantity_ordered) * self.unit_cost).quantize(Decimal("0.01"))


class PurchaseOrderReceipt(Base):
    """One delivery against a purchase order. ``reference`` (e.g. GRN / delivery note number)
    is unique per order, so the same delivery cannot be booked twice."""

    __tablename__ = "purchase_order_receipts"
    __table_args__ = (
        sa.UniqueConstraint(
            "purchase_order_id", "reference", name="uq_purchase_order_receipts_order_reference"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(
        sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False
    )
    reference: Mapped[str] = mapped_column(sa.String(100), nullable=False)
    notes: Mapped[str | None] = mapped_column(sa.String(500))
    received_by_id: Mapped[int] = mapped_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )

    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="receipts")
    received_by: Mapped[User] = relationship(lazy="selectin")
    items: Mapped[list["PurchaseOrderReceiptItem"]] = relationship(
        back_populates="receipt",
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="PurchaseOrderReceiptItem.id",
    )


class PurchaseOrderReceiptItem(Base):
    __tablename__ = "purchase_order_receipt_items"
    __table_args__ = (sa.CheckConstraint("quantity > 0", name="quantity_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(
        sa.ForeignKey(
            "purchase_order_receipts.id",
            ondelete="CASCADE",
            name="fk_po_receipt_items_receipt_id",
        ),
        nullable=False,
        index=True,
    )
    purchase_order_item_id: Mapped[int] = mapped_column(
        sa.ForeignKey(
            "purchase_order_items.id",
            ondelete="CASCADE",
            name="fk_po_receipt_items_po_item_id",
        ),
        nullable=False,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(sa.Integer, nullable=False)

    receipt: Mapped[PurchaseOrderReceipt] = relationship(back_populates="items")
    purchase_order_item: Mapped[PurchaseOrderItem] = relationship(lazy="selectin")
