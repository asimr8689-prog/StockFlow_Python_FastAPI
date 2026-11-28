"""Import every model so that ``Base.metadata`` is complete (used by Alembic and tests)."""

from app.models.audit import AuditLog, IdempotencyKey
from app.models.catalog import Category, Product, ProductSupplier, Supplier
from app.models.enums import MovementType, PurchaseOrderStatus, UserRole
from app.models.inventory import (
    InventoryBalance,
    InventoryMovement,
    StockTransfer,
    StockTransferItem,
)
from app.models.purchase_order import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderReceipt,
    PurchaseOrderReceiptItem,
)
from app.models.user import AuthSession, RefreshToken, User, user_warehouses
from app.models.warehouse import Warehouse

__all__ = [
    "AuditLog",
    "AuthSession",
    "Category",
    "IdempotencyKey",
    "InventoryBalance",
    "InventoryMovement",
    "MovementType",
    "Product",
    "ProductSupplier",
    "PurchaseOrder",
    "PurchaseOrderItem",
    "PurchaseOrderReceipt",
    "PurchaseOrderReceiptItem",
    "PurchaseOrderStatus",
    "RefreshToken",
    "StockTransfer",
    "StockTransferItem",
    "Supplier",
    "User",
    "UserRole",
    "Warehouse",
    "user_warehouses",
]
