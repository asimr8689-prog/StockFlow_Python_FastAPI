"""Reporting queries. All aggregation happens in PostgreSQL (SUM/COUNT/GROUP BY); rows are
never loaded into Python just to be counted."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.core.cache import (
    CATALOG_NAMESPACE,
    INVENTORY_NAMESPACE,
    build_key,
    cache_get_json,
    cache_set_json,
)
from app.core.config import get_settings
from app.models.catalog import Product, Supplier
from app.models.enums import MovementType, PurchaseOrderStatus
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.purchase_order import PurchaseOrder, PurchaseOrderItem
from app.models.warehouse import Warehouse
from app.utils.pagination import date_range_bounds

ZERO = Decimal("0.00")


def _money(value: Any) -> Decimal:
    return Decimal(value or 0).quantize(Decimal("0.01"))


class ReportService:
    def __init__(self, db: Session) -> None:
        self.db = db

    # --- stock levels --------------------------------------------------------------------

    def _product_totals(self, warehouse_ids: set[int] | None, warehouse_id: int | None) -> Any:
        """Subquery: one row per active product with its on-hand quantity (0 if no rows)."""
        join_cond = InventoryBalance.product_id == Product.id
        if warehouse_id is not None:
            join_cond = join_cond & (InventoryBalance.warehouse_id == warehouse_id)
        elif warehouse_ids is not None:
            join_cond = join_cond & InventoryBalance.warehouse_id.in_(warehouse_ids or {-1})
        quantity = func.coalesce(func.sum(InventoryBalance.quantity), 0).label("quantity")
        return (
            select(
                Product.id.label("product_id"),
                Product.sku.label("sku"),
                Product.name.label("name"),
                Product.reorder_level.label("reorder_level"),
                quantity,
            )
            .select_from(Product)
            .outerjoin(InventoryBalance, join_cond)
            .where(Product.is_active.is_(True))
            .group_by(Product.id)
            .subquery()
        )

    def stock_levels(
        self,
        *,
        kind: str,
        warehouse_id: int | None = None,
        warehouse_ids: set[int] | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """``kind`` = ``low`` (0 < qty <= reorder level) or ``out`` (qty == 0)."""
        totals = self._product_totals(warehouse_ids, warehouse_id)
        stmt = select(totals)
        if kind == "low":
            stmt = stmt.where(totals.c.quantity > 0, totals.c.quantity <= totals.c.reorder_level)
            stmt = stmt.order_by((totals.c.quantity - totals.c.reorder_level).asc(), totals.c.sku)
        else:
            stmt = stmt.where(totals.c.quantity == 0).order_by(totals.c.sku)
        rows = self.db.execute(stmt.limit(limit)).mappings().all()
        return [
            {
                "product_id": row["product_id"],
                "sku": row["sku"],
                "name": row["name"],
                "reorder_level": row["reorder_level"],
                "quantity": int(row["quantity"]),
            }
            for row in rows
        ]

    # --- overview ------------------------------------------------------------------------

    def overview(self) -> dict[str, Any]:
        key = build_key((CATALOG_NAMESPACE, INVENTORY_NAMESPACE), "reports:overview")
        cached = cache_get_json(key)
        if cached is not None:
            return dict(cached)

        totals = self._product_totals(None, None)
        counts = self.db.execute(
            select(
                func.count().label("products"),
                func.count()
                .filter(totals.c.quantity > 0, totals.c.quantity <= totals.c.reorder_level)
                .label("low"),
                func.count().filter(totals.c.quantity == 0).label("out"),
            ).select_from(totals)
        ).one()
        stock = self.db.execute(
            select(
                func.coalesce(func.sum(InventoryBalance.quantity), 0),
                func.coalesce(func.sum(InventoryBalance.quantity * Product.cost_price), 0),
            )
            .select_from(InventoryBalance)
            .join(Product, Product.id == InventoryBalance.product_id)
        ).one()
        result = {
            "total_products": int(counts.products),
            "total_warehouses": int(
                self.db.scalar(
                    select(func.count()).select_from(Warehouse).where(Warehouse.is_active)
                )
                or 0
            ),
            "total_suppliers": int(
                self.db.scalar(select(func.count()).select_from(Supplier).where(Supplier.is_active))
                or 0
            ),
            "total_quantity": int(stock[0]),
            "stock_valuation": str(_money(stock[1])),
            "low_stock_products": int(counts.low),
            "out_of_stock_products": int(counts.out),
            "generated_at": datetime.now(UTC).isoformat(),
        }
        cache_set_json(key, result, get_settings().report_cache_ttl_seconds)
        return result

    # --- valuation -----------------------------------------------------------------------

    def valuation(self) -> dict[str, Any]:
        value = func.coalesce(func.sum(InventoryBalance.quantity * Product.cost_price), 0)
        qty = func.coalesce(func.sum(InventoryBalance.quantity), 0)
        rows = self.db.execute(
            select(Warehouse.id, Warehouse.code, Warehouse.name, qty, value)
            .select_from(Warehouse)
            .outerjoin(InventoryBalance, InventoryBalance.warehouse_id == Warehouse.id)
            .outerjoin(Product, Product.id == InventoryBalance.product_id)
            .group_by(Warehouse.id)
            .order_by(Warehouse.code)
        ).all()
        by_warehouse = [
            {
                "warehouse_id": row[0],
                "code": row[1],
                "name": row[2],
                "total_quantity": int(row[3]),
                "stock_value": _money(row[4]),
            }
            for row in rows
        ]
        return {
            "total_quantity": sum(r["total_quantity"] for r in by_warehouse),
            "total_value": sum((r["stock_value"] for r in by_warehouse), ZERO),
            "by_warehouse": by_warehouse,
        }

    # --- warehouse summaries -------------------------------------------------------------

    def warehouse_summaries(self, warehouse_ids: set[int] | None = None) -> list[dict[str, Any]]:
        per_product = (
            select(
                InventoryBalance.warehouse_id.label("warehouse_id"),
                InventoryBalance.quantity.label("quantity"),
                (InventoryBalance.quantity * Product.cost_price).label("value"),
                Product.reorder_level.label("reorder_level"),
            )
            .join(Product, Product.id == InventoryBalance.product_id)
            .where(Product.is_active.is_(True))
            .subquery()
        )
        stmt = (
            select(
                Warehouse.id,
                Warehouse.code,
                Warehouse.name,
                Warehouse.is_active,
                func.count(per_product.c.quantity).filter(per_product.c.quantity > 0),
                func.coalesce(func.sum(per_product.c.quantity), 0),
                func.coalesce(func.sum(per_product.c.value), 0),
                func.count(per_product.c.quantity).filter(
                    per_product.c.quantity > 0,
                    per_product.c.quantity <= per_product.c.reorder_level,
                ),
                func.count(per_product.c.quantity).filter(per_product.c.quantity == 0),
            )
            .select_from(Warehouse)
            .outerjoin(per_product, per_product.c.warehouse_id == Warehouse.id)
            .group_by(Warehouse.id)
            .order_by(Warehouse.code)
        )
        if warehouse_ids is not None:
            stmt = stmt.where(Warehouse.id.in_(warehouse_ids or {-1}))
        return [
            {
                "warehouse_id": row[0],
                "code": row[1],
                "name": row[2],
                "is_active": row[3],
                "product_count": int(row[4]),
                "total_quantity": int(row[5]),
                "stock_value": _money(row[6]),
                "low_stock_count": int(row[7]),
                "out_of_stock_count": int(row[8]),
            }
            for row in self.db.execute(stmt).all()
        ]

    # --- movements -----------------------------------------------------------------------

    def movement_summary(
        self,
        *,
        date_from: date | None,
        date_to: date | None,
        warehouse_id: int | None,
        product_id: int | None,
    ) -> dict[str, Any]:
        start, end = date_range_bounds(date_from, date_to)
        delta = InventoryMovement.quantity_delta
        stmt = select(
            InventoryMovement.movement_type,
            func.count(),
            func.coalesce(func.sum(case((delta > 0, delta), else_=0)), 0),
            func.coalesce(func.sum(case((delta < 0, -delta), else_=0)), 0),
        ).group_by(InventoryMovement.movement_type)
        if start is not None:
            stmt = stmt.where(InventoryMovement.created_at >= start)
        if end is not None:
            stmt = stmt.where(InventoryMovement.created_at < end)
        if warehouse_id is not None:
            stmt = stmt.where(InventoryMovement.warehouse_id == warehouse_id)
        if product_id is not None:
            stmt = stmt.where(InventoryMovement.product_id == product_id)
        found = {row[0]: row for row in self.db.execute(stmt).all()}
        rows = [
            {
                "movement_type": movement_type,
                "movement_count": int(found[movement_type][1]) if movement_type in found else 0,
                "units_in": int(found[movement_type][2]) if movement_type in found else 0,
                "units_out": int(found[movement_type][3]) if movement_type in found else 0,
            }
            for movement_type in MovementType
        ]
        return {"date_from": date_from, "date_to": date_to, "rows": rows}

    # --- purchase orders -----------------------------------------------------------------

    def purchase_order_summary(
        self, *, date_from: date | None, date_to: date | None, supplier_id: int | None
    ) -> dict[str, Any]:
        start, end = date_range_bounds(date_from, date_to)
        order_values = (
            select(
                PurchaseOrderItem.purchase_order_id.label("po_id"),
                func.sum(PurchaseOrderItem.quantity_ordered * PurchaseOrderItem.unit_cost).label(
                    "value"
                ),
            )
            .group_by(PurchaseOrderItem.purchase_order_id)
            .subquery()
        )
        stmt = (
            select(
                PurchaseOrder.status,
                func.count(PurchaseOrder.id),
                func.coalesce(func.sum(order_values.c.value), 0),
            )
            .select_from(PurchaseOrder)
            .outerjoin(order_values, order_values.c.po_id == PurchaseOrder.id)
            .group_by(PurchaseOrder.status)
        )
        if start is not None:
            stmt = stmt.where(PurchaseOrder.created_at >= start)
        if end is not None:
            stmt = stmt.where(PurchaseOrder.created_at < end)
        if supplier_id is not None:
            stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
        found = {row[0]: row for row in self.db.execute(stmt).all()}
        by_status = [
            {
                "status": status,
                "order_count": int(found[status][1]) if status in found else 0,
                "total_value": _money(found[status][2]) if status in found else ZERO,
            }
            for status in PurchaseOrderStatus
        ]
        return {
            "date_from": date_from,
            "date_to": date_to,
            "total_orders": sum(r["order_count"] for r in by_status),
            "total_value": sum((r["total_value"] for r in by_status), ZERO),
            "by_status": by_status,
        }
