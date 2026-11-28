"""Development seed data.

Usage (after ``alembic upgrade head``):

    python -m scripts.seed

* Refuses to run when ENVIRONMENT=production.
* Demo users get the password from SEED_DEMO_PASSWORD (see .env.example). These accounts
  are for local development only.
* Idempotent: records are matched by natural keys (email, SKU, code). Existing rows are left
  untouched, opening stock is only booked for empty locations, and the sample purchase orders
  are only created once. Running it repeatedly is safe; it never deletes anything.
* All stock is booked through InventoryService, so the seed also produces a realistic,
  fully consistent movement ledger.
"""

import sys
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import (
    Category,
    InventoryBalance,
    Product,
    ProductSupplier,
    PurchaseOrder,
    Supplier,
    User,
    Warehouse,
)
from app.models.enums import UserRole
from app.schemas.inventory import StockChangeRequest, TransferItemIn, TransferRequest
from app.schemas.purchase_order import POCreate, POItemIn, POReceiveRequest, ReceiptLineIn
from app.services.inventory_service import InventoryService
from app.services.purchase_order_service import PurchaseOrderService

SEED_MARKER = "[seed]"

USERS = [
    ("admin@stockflow.dev", "Ada Admin", UserRole.ADMIN, []),
    ("manager@stockflow.dev", "Max Manager", UserRole.INVENTORY_MANAGER, []),
    ("staff.north@stockflow.dev", "Sam North", UserRole.STAFF, ["WH-NORTH"]),
    ("staff.south@stockflow.dev", "Sara South", UserRole.STAFF, ["WH-SOUTH"]),
]

WAREHOUSES = [
    ("WH-NORTH", "North Distribution Centre", "12 Harbour Road, Northport"),
    ("WH-SOUTH", "South Fulfilment Hub", "88 Industrial Park, Southvale"),
]

CATEGORIES = [
    ("Computers", "Laptops, desktops and accessories"),
    ("Networking", "Routers, switches and cabling"),
    ("Peripherals", "Keyboards, mice and monitors"),
    ("Office Supplies", "Paper, toner and stationery"),
    ("Storage", "Drives and memory"),
]

SUPPLIERS = [
    (
        "TECHSRC",
        "TechSource Distribution",
        "Priya Nair",
        "orders@techsource.example.com",
        "+1 555 0100",
    ),
    ("NETWISE", "NetWise Components", "Liam Chen", "sales@netwise.example.com", "+1 555 0101"),
    (
        "OFFICEPRO",
        "OfficePro Supplies",
        "Maria Lopez",
        "hello@officepro.example.com",
        "+1 555 0102",
    ),
]

# sku, name, category, cost, price, reorder level, supplier code, (north qty, south qty)
PRODUCTS = [
    ("LAP-14-PRO", 'Laptop 14" Pro', "Computers", "780.00", "1099.00", 5, "TECHSRC", (18, 6)),
    ("LAP-15-STD", 'Laptop 15" Standard', "Computers", "520.00", "749.00", 5, "TECHSRC", (25, 12)),
    ("DSK-MINI", "Mini Desktop PC", "Computers", "410.00", "599.00", 3, "TECHSRC", (4, 0)),
    (
        "DOCK-USB-C",
        "USB-C Docking Station",
        "Computers",
        "95.00",
        "149.00",
        10,
        "TECHSRC",
        (40, 22),
    ),
    ("RTR-AX3000", "Wi-Fi 6 Router AX3000", "Networking", "88.00", "139.00", 8, "NETWISE", (30, 7)),
    ("SW-24P", "24-Port Gigabit Switch", "Networking", "140.00", "219.00", 4, "NETWISE", (9, 2)),
    ("CAB-CAT6-3M", "Cat6 Patch Cable 3m", "Networking", "1.80", "4.99", 100, "NETWISE", (450, 60)),
    ("AP-CEIL", "Ceiling Access Point", "Networking", "120.00", "189.00", 5, "NETWISE", (0, 0)),
    ("KBD-MECH", "Mechanical Keyboard", "Peripherals", "45.00", "79.00", 15, "TECHSRC", (60, 35)),
    ("MSE-WL", "Wireless Mouse", "Peripherals", "9.50", "24.99", 25, "TECHSRC", (120, 18)),
    ("MON-27-4K", '27" 4K Monitor', "Peripherals", "260.00", "379.00", 6, "TECHSRC", (14, 5)),
    ("HDS-USB", "USB Headset", "Peripherals", "18.00", "39.00", 20, "TECHSRC", (75, 40)),
    (
        "PPR-A4-500",
        "A4 Copy Paper (500 sheets)",
        "Office Supplies",
        "3.20",
        "6.50",
        200,
        "OFFICEPRO",
        (900, 150),
    ),
    (
        "TNR-BLK-85A",
        "Black Toner Cartridge 85A",
        "Office Supplies",
        "38.00",
        "64.00",
        12,
        "OFFICEPRO",
        (20, 9),
    ),
    (
        "PEN-GEL-12",
        "Gel Pens (12-pack)",
        "Office Supplies",
        "4.10",
        "8.99",
        50,
        "OFFICEPRO",
        (300, 80),
    ),
    ("SSD-1TB", "NVMe SSD 1TB", "Storage", "62.00", "99.00", 10, "TECHSRC", (45, 3)),
    ("RAM-16G", "16GB DDR5 Memory Module", "Storage", "41.00", "69.00", 10, "TECHSRC", (38, 11)),
    ("USB-64G", "USB Flash Drive 64GB", "Storage", "5.20", "12.99", 40, "TECHSRC", (200, 0)),
]


def _get_or_create_user(
    db: Session, email: str, name: str, role: UserRole, password: str
) -> tuple[User, bool]:
    user = db.scalar(select(User).where(User.email == email))
    if user:
        return user, False
    user = User(email=email, full_name=name, role=role, hashed_password=hash_password(password))
    db.add(user)
    db.flush()
    return user, True


def seed(db: Session, password: str) -> dict[str, int]:
    created = {"users": 0, "warehouses": 0, "categories": 0, "suppliers": 0, "products": 0}

    warehouses: dict[str, Warehouse] = {}
    for code, name, address in WAREHOUSES:
        warehouse = db.scalar(select(Warehouse).where(Warehouse.code == code))
        if warehouse is None:
            warehouse = Warehouse(code=code, name=name, address=address)
            db.add(warehouse)
            created["warehouses"] += 1
        warehouses[code] = warehouse
    db.flush()

    users: dict[UserRole, User] = {}
    for email, name, role, warehouse_codes in USERS:
        user, is_new = _get_or_create_user(db, email, name, role, password)
        if is_new:
            user.warehouses = [warehouses[c] for c in warehouse_codes]
            created["users"] += 1
        users.setdefault(role, user)

    categories: dict[str, Category] = {}
    for name, description in CATEGORIES:
        category = db.scalar(select(Category).where(Category.name == name))
        if category is None:
            category = Category(name=name, description=description)
            db.add(category)
            created["categories"] += 1
        categories[name] = category

    suppliers: dict[str, Supplier] = {}
    for code, name, contact, email, phone in SUPPLIERS:
        supplier = db.scalar(select(Supplier).where(Supplier.code == code))
        if supplier is None:
            supplier = Supplier(
                code=code, name=name, contact_name=contact, email=email, phone=phone
            )
            db.add(supplier)
            created["suppliers"] += 1
        suppliers[code] = supplier
    db.flush()

    products: dict[str, Product] = {}
    for sku, name, category, cost, price, reorder, supplier_code, _ in PRODUCTS:
        product = db.scalar(select(Product).where(Product.sku == sku))
        if product is None:
            product = Product(
                sku=sku,
                name=name,
                category_id=categories[category].id,
                cost_price=Decimal(cost),
                selling_price=Decimal(price),
                reorder_level=reorder,
            )
            db.add(product)
            db.flush()
            db.add(
                ProductSupplier(
                    product_id=product.id,
                    supplier_id=suppliers[supplier_code].id,
                    unit_cost=Decimal(cost),
                    lead_time_days=7,
                    is_preferred=True,
                )
            )
            created["products"] += 1
        products[sku] = product
    db.commit()

    # Opening stock through the ledger, only for locations that have never had stock.
    admin = users[UserRole.ADMIN]
    inventory = InventoryService(db)
    for sku, *_, quantities in PRODUCTS:
        for code, quantity in zip(("WH-NORTH", "WH-SOUTH"), quantities, strict=True):
            exists = db.scalar(
                select(InventoryBalance.id).where(
                    InventoryBalance.product_id == products[sku].id,
                    InventoryBalance.warehouse_id == warehouses[code].id,
                )
            )
            if quantity > 0 and exists is None:
                inventory.stock_in(
                    admin,
                    StockChangeRequest(
                        product_id=products[sku].id,
                        warehouse_id=warehouses[code].id,
                        quantity=quantity,
                        reason=f"{SEED_MARKER} opening balance",
                    ),
                )
    db.commit()

    already_seeded = db.scalar(
        select(PurchaseOrder.id).where(PurchaseOrder.notes.startswith(SEED_MARKER))
    )
    if already_seeded is None:
        _seed_activity(db, users, warehouses, suppliers, products)
    return created


def _seed_activity(
    db: Session,
    users: dict[UserRole, User],
    warehouses: dict[str, Warehouse],
    suppliers: dict[str, Supplier],
    products: dict[str, Product],
) -> None:
    admin, manager = users[UserRole.ADMIN], users[UserRole.INVENTORY_MANAGER]
    north, south = warehouses["WH-NORTH"], warehouses["WH-SOUTH"]
    inventory = InventoryService(db)

    # A few day-to-day movements.
    inventory.stock_out(
        users[UserRole.STAFF],
        StockChangeRequest(
            product_id=products["MSE-WL"].id,
            warehouse_id=north.id,
            quantity=12,
            reason="Order #1001",
        ),
    )
    inventory.transfer(
        manager,
        TransferRequest(
            source_warehouse_id=north.id,
            destination_warehouse_id=south.id,
            items=[
                TransferItemIn(product_id=products["SSD-1TB"].id, quantity=10),
                TransferItemIn(product_id=products["USB-64G"].id, quantity=50),
            ],
            notes=f"{SEED_MARKER} rebalance South stock",
        ),
    )
    db.commit()

    po_service = PurchaseOrderService(db)

    def make_po(
        supplier: str, warehouse: Warehouse, lines: list[tuple[str, int]], note: str
    ) -> PurchaseOrder:
        return po_service.create(
            manager,
            POCreate(
                supplier_id=suppliers[supplier].id,
                warehouse_id=warehouse.id,
                notes=f"{SEED_MARKER} {note}",
                items=[
                    POItemIn(
                        product_id=products[sku].id,
                        quantity=qty,
                        unit_cost=products[sku].cost_price,
                    )
                    for sku, qty in lines
                ],
            ),
        )

    # 1) Draft order.
    make_po("NETWISE", north, [("AP-CEIL", 10), ("SW-24P", 4)], "draft restock")
    # 2) Submitted, awaiting approval.
    submitted = make_po("OFFICEPRO", south, [("TNR-BLK-85A", 20)], "toner restock")
    po_service.submit(manager, submitted.id)
    # 3) Approved and partially received.
    partial = make_po("TECHSRC", north, [("DSK-MINI", 10), ("LAP-14-PRO", 5)], "Q4 computers")
    po_service.submit(manager, partial.id)
    po_service.approve(admin, partial.id, "Budget approved")
    po_service.receive(
        manager,
        partial.id,
        POReceiveRequest(
            reference="GRN-SEED-001",
            items=[ReceiptLineIn(item_id=partial.items[0].id, quantity=6)],
        ),
    )
    db.commit()


def main() -> int:
    settings = get_settings()
    if settings.is_production:
        print("Refusing to seed a production environment.", file=sys.stderr)
        return 1
    password = settings.seed_demo_password.get_secret_value() if settings.seed_demo_password else ""
    if len(password) < 12:
        print(
            "Set SEED_DEMO_PASSWORD (at least 12 characters, letters and digits) in your .env.",
            file=sys.stderr,
        )
        return 1
    with SessionLocal() as db:
        created = seed(db, password)
    print("Seed complete. Newly created:", ", ".join(f"{k}={v}" for k, v in created.items()))
    print("Demo logins (development only):", ", ".join(email for email, *_ in USERS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
