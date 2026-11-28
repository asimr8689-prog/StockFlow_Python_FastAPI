"""Small helpers that insert committed test data directly through the ORM."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_password
from app.models import (
    AuthSession,
    Category,
    InventoryBalance,
    Product,
    Supplier,
    User,
    Warehouse,
)
from app.models.enums import UserRole

DEFAULT_PASSWORD = "Sup3r-Secret-Pass"


def create_user(
    db: Session,
    email: str,
    role: UserRole,
    *,
    password: str = DEFAULT_PASSWORD,
    warehouses: list[Warehouse] | None = None,
    is_active: bool = True,
) -> User:
    user = User(
        email=email,
        full_name=email.split("@")[0].title(),
        hashed_password=hash_password(password),
        role=role,
        is_active=is_active,
    )
    user.warehouses = list(warehouses or [])
    db.add(user)
    db.commit()
    return user


def auth_headers(db: Session, user: User) -> dict[str, str]:
    """Create a login session directly and return a Bearer header for it."""
    session = AuthSession(
        id=uuid.uuid4(),
        user_id=user.id,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    db.add(session)
    db.commit()
    token, _ = create_access_token(
        user_id=user.id,
        session_id=session.id,
        role=user.role.value,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {token}"}


def create_warehouse(db: Session, code: str, name: str, *, is_active: bool = True) -> Warehouse:
    warehouse = Warehouse(code=code, name=name, is_active=is_active)
    db.add(warehouse)
    db.commit()
    return warehouse


def create_category(db: Session, name: str = "Electronics") -> Category:
    category = Category(name=name)
    db.add(category)
    db.commit()
    return category


def create_supplier(db: Session, code: str = "SUP-1", name: str = "Acme Supply") -> Supplier:
    supplier = Supplier(code=code, name=name, email="orders@acme.test")
    db.add(supplier)
    db.commit()
    return supplier


def create_product(
    db: Session,
    sku: str = "SKU-001",
    *,
    name: str | None = None,
    cost: str = "10.00",
    price: str = "15.00",
    reorder_level: int = 5,
    category: Category | None = None,
    is_active: bool = True,
) -> Product:
    product = Product(
        sku=sku,
        name=name or f"Product {sku}",
        cost_price=Decimal(cost),
        selling_price=Decimal(price),
        reorder_level=reorder_level,
        category_id=category.id if category else None,
        is_active=is_active,
    )
    db.add(product)
    db.commit()
    return product


def set_stock(db: Session, product: Product, warehouse: Warehouse, quantity: int) -> None:
    """Seed a balance directly (bypasses the ledger; only for arranging test state)."""
    balance = db.scalar(
        select(InventoryBalance).where(
            InventoryBalance.product_id == product.id,
            InventoryBalance.warehouse_id == warehouse.id,
        )
    )
    if balance is None:
        db.add(
            InventoryBalance(product_id=product.id, warehouse_id=warehouse.id, quantity=quantity)
        )
    else:
        balance.quantity = quantity
    db.commit()


def stock_of(db: Session, product_id: int, warehouse_id: int) -> int:
    db.expire_all()
    value = db.scalar(
        select(InventoryBalance.quantity).where(
            InventoryBalance.product_id == product_id,
            InventoryBalance.warehouse_id == warehouse_id,
        )
    )
    return int(value or 0)
