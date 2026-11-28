import pytest

from app.core.permissions import (
    ROLE_PERMISSIONS,
    Permission,
    has_global_warehouse_access,
    has_permission,
)
from app.models.enums import UserRole


def test_admin_has_every_permission() -> None:
    assert ROLE_PERMISSIONS[UserRole.ADMIN] == frozenset(Permission)


@pytest.mark.parametrize(
    "permission",
    [
        Permission.USERS_MANAGE,
        Permission.AUDIT_LOGS_READ,
        Permission.PURCHASE_ORDERS_APPROVE,
        Permission.WAREHOUSES_MANAGE,
        Permission.CATEGORIES_MANAGE,
    ],
)
def test_admin_only_permissions(permission: Permission) -> None:
    assert has_permission(UserRole.ADMIN, permission)
    assert not has_permission(UserRole.INVENTORY_MANAGER, permission)
    assert not has_permission(UserRole.STAFF, permission)


@pytest.mark.parametrize(
    "permission",
    [
        Permission.PRODUCTS_MANAGE,
        Permission.SUPPLIERS_MANAGE,
        Permission.INVENTORY_ADJUST,
        Permission.INVENTORY_TRANSFER,
        Permission.PURCHASE_ORDERS_MANAGE,
        Permission.PURCHASE_ORDERS_RECEIVE,
        Permission.REPORTS_READ,
    ],
)
def test_manager_but_not_staff_permissions(permission: Permission) -> None:
    assert has_permission(UserRole.INVENTORY_MANAGER, permission)
    assert not has_permission(UserRole.STAFF, permission)


def test_staff_permissions_are_minimal() -> None:
    assert ROLE_PERMISSIONS[UserRole.STAFF] == {
        Permission.WAREHOUSES_READ,
        Permission.CATEGORIES_READ,
        Permission.PRODUCTS_READ,
        Permission.INVENTORY_READ,
        Permission.INVENTORY_MOVE,
    }


def test_role_hierarchy_is_monotonic() -> None:
    staff = ROLE_PERMISSIONS[UserRole.STAFF]
    manager = ROLE_PERMISSIONS[UserRole.INVENTORY_MANAGER]
    admin = ROLE_PERMISSIONS[UserRole.ADMIN]
    assert staff < manager < admin


def test_only_staff_is_warehouse_scoped() -> None:
    assert has_global_warehouse_access(UserRole.ADMIN)
    assert has_global_warehouse_access(UserRole.INVENTORY_MANAGER)
    assert not has_global_warehouse_access(UserRole.STAFF)
