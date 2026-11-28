from datetime import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

MONEY = sa.Numeric(12, 2)


class Category(TimestampMixin, Base):
    __tablename__ = "categories"
    __table_args__ = (sa.UniqueConstraint("name", name="uq_categories_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(sa.Text)


class Supplier(TimestampMixin, Base):
    __tablename__ = "suppliers"
    __table_args__ = (sa.UniqueConstraint("code", name="uq_suppliers_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    name: Mapped[str] = mapped_column(sa.String(200), nullable=False, index=True)
    contact_name: Mapped[str | None] = mapped_column(sa.String(200))
    email: Mapped[str | None] = mapped_column(sa.String(320))
    phone: Mapped[str | None] = mapped_column(sa.String(50))
    address: Mapped[str | None] = mapped_column(sa.Text)
    is_active: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.true()
    )


class Product(TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        sa.UniqueConstraint("sku", name="uq_products_sku"),
        sa.CheckConstraint("cost_price >= 0", name="cost_price_non_negative"),
        sa.CheckConstraint("selling_price >= 0", name="selling_price_non_negative"),
        sa.CheckConstraint("reorder_level >= 0", name="reorder_level_non_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    name: Mapped[str] = mapped_column(sa.String(200), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(sa.Text)
    category_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("categories.id", ondelete="RESTRICT"), index=True
    )
    image_url: Mapped[str | None] = mapped_column(sa.String(2048))
    unit_of_measure: Mapped[str] = mapped_column(
        sa.String(20), nullable=False, default="unit", server_default="unit"
    )
    cost_price: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    selling_price: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    # Minimum stock threshold: at or below this total quantity the product is "low stock".
    reorder_level: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )
    is_active: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.true(), index=True
    )

    category: Mapped[Category | None] = relationship(lazy="selectin")
    supplier_links: Mapped[list["ProductSupplier"]] = relationship(
        back_populates="product", lazy="selectin", cascade="all, delete-orphan"
    )


class ProductSupplier(Base):
    """Which suppliers can supply a product, with supplier-specific terms."""

    __tablename__ = "product_suppliers"
    __table_args__ = (
        sa.CheckConstraint("unit_cost IS NULL OR unit_cost >= 0", name="unit_cost_non_negative"),
        sa.CheckConstraint(
            "lead_time_days IS NULL OR lead_time_days >= 0", name="lead_time_non_negative"
        ),
    )

    product_id: Mapped[int] = mapped_column(
        sa.ForeignKey("products.id", ondelete="CASCADE"), primary_key=True
    )
    supplier_id: Mapped[int] = mapped_column(
        sa.ForeignKey("suppliers.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    supplier_sku: Mapped[str | None] = mapped_column(sa.String(64))
    unit_cost: Mapped[Decimal | None] = mapped_column(MONEY)
    lead_time_days: Mapped[int | None] = mapped_column(sa.Integer)
    is_preferred: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )

    product: Mapped[Product] = relationship(back_populates="supplier_links")
    supplier: Mapped[Supplier] = relationship(lazy="selectin")
