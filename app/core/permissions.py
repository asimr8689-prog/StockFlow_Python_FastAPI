"""Role-based access control.

Roles are stored on the user record; the role -> permission matrix lives here so that it is
version-controlled, reviewed and tested together with the code that enforces it. Every
protected endpoint declares the permission it needs via ``require_permission``.
"""

from enum import StrEnum

from app.models.enums import UserRole


class Permission(StrEnum):
    USERS_MANAGE = "users:manage"

    WAREHOUSES_READ = "warehouses:read"
    WAREHOUSES_MANAGE = "warehouses:manage"

    CATEGORIES_READ = "categories:read"
    CATEGORIES_MANAGE = "categories:manage"

    PRODUCTS_READ = "products:read"
    PRODUCTS_MANAGE = "products:manage"

    SUPPLIERS_READ = "suppliers:read"
    SUPPLIERS_MANAGE = "suppliers:manage"

    INVENTORY_READ = "inventory:read"
    INVENTORY_MOVE = "inventory:move"  # stock in / stock out
    INVENTORY_ADJUST = "inventory:adjust"  # set counted quantity
    INVENTORY_TRANSFER = "inventory:transfer"

    PURCHASE_ORDERS_READ = "purchase_orders:read"
    PURCHASE_ORDERS_MANAGE = "purchase_orders:manage"  # create, edit drafts, submit, cancel
    PURCHASE_ORDERS_APPROVE = "purchase_orders:approve"  # approve / reject
    PURCHASE_ORDERS_RECEIVE = "purchase_orders:receive"

    REPORTS_READ = "reports:read"
    AUDIT_LOGS_READ = "audit_logs:read"


_STAFF = frozenset(
    {
        Permission.WAREHOUSES_READ,
        Permission.CATEGORIES_READ,
        Permission.PRODUCTS_READ,
        Permission.INVENTORY_READ,
        Permission.INVENTORY_MOVE,
    }
)

_INVENTORY_MANAGER = _STAFF | frozenset(
    {
        Permission.PRODUCTS_MANAGE,
        Permission.SUPPLIERS_READ,
        Permission.SUPPLIERS_MANAGE,
        Permission.INVENTORY_ADJUST,
        Permission.INVENTORY_TRANSFER,
        Permission.PURCHASE_ORDERS_READ,
        Permission.PURCHASE_ORDERS_MANAGE,
        Permission.PURCHASE_ORDERS_RECEIVE,
        Permission.REPORTS_READ,
    }
)

_ADMIN = frozenset(Permission)

ROLE_PERMISSIONS: dict[UserRole, frozenset[Permission]] = {
    UserRole.ADMIN: _ADMIN,
    UserRole.INVENTORY_MANAGER: _INVENTORY_MANAGER,
    UserRole.STAFF: _STAFF,
}


def has_permission(role: UserRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


def has_global_warehouse_access(role: UserRole) -> bool:
    """Admins and inventory managers see every warehouse; staff only their assigned ones."""
    return role in (UserRole.ADMIN, UserRole.INVENTORY_MANAGER)
