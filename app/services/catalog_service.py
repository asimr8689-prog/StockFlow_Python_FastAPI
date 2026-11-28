"""Categories, products, suppliers and the product <-> supplier relationship."""

from typing import Any

from sqlalchemy import Select, delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.cache import CATALOG_NAMESPACE, bump_namespace
from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.db.session import run_after_commit
from app.models.catalog import Category, Product, ProductSupplier, Supplier
from app.models.purchase_order import PurchaseOrder
from app.models.user import User
from app.repositories.base import exists, get_or_404
from app.schemas.catalog import (
    CategoryCreate,
    CategoryUpdate,
    ProductCreate,
    ProductSupplierLink,
    ProductUpdate,
    SupplierCreate,
    SupplierUpdate,
)
from app.services.audit_service import diff, record_audit, snapshot
from app.utils.pagination import like_pattern

PRODUCT_AUDIT_FIELDS = (
    "sku",
    "name",
    "description",
    "category_id",
    "image_url",
    "unit_of_measure",
    "cost_price",
    "selling_price",
    "reorder_level",
    "is_active",
)
SUPPLIER_AUDIT_FIELDS = ("code", "name", "contact_name", "email", "phone", "address", "is_active")


def _invalidate_catalog(db: Session) -> None:
    run_after_commit(db, lambda: bump_namespace(CATALOG_NAMESPACE))


def _clean(value: Any) -> Any:
    """Convert pydantic URL objects etc. to plain values before they reach the ORM."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if hasattr(value, "unicode_string"):
        return str(value)
    return value


# --- Categories --------------------------------------------------------------------------


class CategoryService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _ensure_unique_name(self, name: str, exclude_id: int | None = None) -> None:
        stmt = select(Category.id).where(func.lower(Category.name) == name.lower())
        if exclude_id is not None:
            stmt = stmt.where(Category.id != exclude_id)
        if self.db.scalar(stmt) is not None:
            raise ConflictError(f"A category named '{name}' already exists.")

    def create(self, actor: User, data: CategoryCreate) -> Category:
        self._ensure_unique_name(data.name)
        category = Category(name=data.name, description=data.description)
        self.db.add(category)
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="category.created",
            entity_type="category",
            entity_id=category.id,
            changes={"name": category.name},
        )
        _invalidate_catalog(self.db)
        return category

    def get(self, category_id: int) -> Category:
        return get_or_404(self.db, Category, category_id, "Category")

    def list_statement(self, q: str | None) -> Select[tuple[Category]]:
        stmt = select(Category)
        if q:
            stmt = stmt.where(Category.name.ilike(like_pattern(q), escape="\\"))
        return stmt

    def update(self, actor: User, category_id: int, data: CategoryUpdate) -> Category:
        category = self.get(category_id)
        before = snapshot(category, ("name", "description"))
        values = data.model_dump(exclude_unset=True)
        if "name" in values and values["name"] is None:
            raise BusinessRuleError("Category name cannot be empty.")
        if values.get("name") and values["name"].lower() != category.name.lower():
            self._ensure_unique_name(values["name"], exclude_id=category.id)
        for key, value in values.items():
            setattr(category, key, value)
        self.db.flush()
        changes = diff(before, snapshot(category, ("name", "description")))
        if changes:
            record_audit(
                self.db,
                actor=actor,
                action="category.updated",
                entity_type="category",
                entity_id=category.id,
                changes=changes,
            )
            _invalidate_catalog(self.db)
        return category

    def delete(self, actor: User, category_id: int) -> None:
        category = self.get(category_id)
        if exists(self.db, select(Product.id).where(Product.category_id == category.id)):
            raise ConflictError(
                "Category is still assigned to products. Reassign them before deleting."
            )
        record_audit(
            self.db,
            actor=actor,
            action="category.deleted",
            entity_type="category",
            entity_id=category.id,
            changes={"name": category.name},
        )
        self.db.delete(category)
        self.db.flush()
        _invalidate_catalog(self.db)


# --- Products ----------------------------------------------------------------------------


class ProductService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, product_id: int) -> Product:
        return get_or_404(self.db, Product, product_id, "Product")

    def _ensure_unique_sku(self, sku: str, exclude_id: int | None = None) -> None:
        stmt = select(Product.id).where(Product.sku == sku)
        if exclude_id is not None:
            stmt = stmt.where(Product.id != exclude_id)
        if self.db.scalar(stmt) is not None:
            raise ConflictError(f"A product with SKU '{sku}' already exists.")

    def _ensure_category(self, category_id: int | None) -> None:
        if category_id is not None and self.db.get(Category, category_id) is None:
            raise NotFoundError(f"Category {category_id} was not found.")

    def create(self, actor: User, data: ProductCreate) -> Product:
        self._ensure_unique_sku(data.sku)
        self._ensure_category(data.category_id)
        values = {key: _clean(value) for key, value in data.model_dump().items()}
        product = Product(**values)
        self.db.add(product)
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="product.created",
            entity_type="product",
            entity_id=product.id,
            changes=snapshot(product, PRODUCT_AUDIT_FIELDS),
        )
        _invalidate_catalog(self.db)
        return product

    def update(self, actor: User, product_id: int, data: ProductUpdate) -> Product:
        product = self.get(product_id)
        before = snapshot(product, PRODUCT_AUDIT_FIELDS)
        values = {key: _clean(v) for key, v in data.model_dump(exclude_unset=True).items()}

        for required in ("sku", "name", "cost_price", "selling_price", "reorder_level"):
            if required in values and values[required] is None:
                raise BusinessRuleError(f"'{required}' cannot be null.")
        if "sku" in values and values["sku"] != product.sku:
            self._ensure_unique_sku(values["sku"], exclude_id=product.id)
        if "category_id" in values:
            self._ensure_category(values["category_id"])

        cost = values.get("cost_price", product.cost_price)
        selling = values.get("selling_price", product.selling_price)
        if selling < cost:
            raise BusinessRuleError("selling_price must not be lower than cost_price.")

        for key, value in values.items():
            setattr(product, key, value)
        self.db.flush()
        changes = diff(before, snapshot(product, PRODUCT_AUDIT_FIELDS))
        if changes:
            record_audit(
                self.db,
                actor=actor,
                action="product.updated",
                entity_type="product",
                entity_id=product.id,
                changes=changes,
            )
            _invalidate_catalog(self.db)
        return product

    def archive(self, actor: User, product_id: int) -> Product:
        """Soft delete. Products are referenced by the stock ledger and purchase orders, so
        rows are never physically removed; archived products cannot receive new movements."""
        product = self.get(product_id)
        if not product.is_active:
            return product
        product.is_active = False
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="product.archived",
            entity_type="product",
            entity_id=product.id,
            changes={"is_active": {"from": True, "to": False}},
        )
        _invalidate_catalog(self.db)
        return product

    def list_statement(
        self,
        *,
        q: str | None,
        category_id: int | None,
        supplier_id: int | None,
        is_active: bool | None,
    ) -> Select[tuple[Product]]:
        stmt = select(Product)
        if q:
            pattern = like_pattern(q)
            stmt = stmt.where(
                or_(
                    Product.name.ilike(pattern, escape="\\"),
                    Product.sku.ilike(pattern, escape="\\"),
                )
            )
        if category_id is not None:
            stmt = stmt.where(Product.category_id == category_id)
        if supplier_id is not None:
            stmt = stmt.where(
                Product.id.in_(
                    select(ProductSupplier.product_id).where(
                        ProductSupplier.supplier_id == supplier_id
                    )
                )
            )
        if is_active is not None:
            stmt = stmt.where(Product.is_active.is_(is_active))
        return stmt

    def link_supplier(
        self, actor: User, product_id: int, data: ProductSupplierLink
    ) -> ProductSupplier:
        product = self.get(product_id)
        supplier = get_or_404(self.db, Supplier, data.supplier_id, "Supplier")
        if not supplier.is_active:
            raise BusinessRuleError("Cannot link an archived supplier.")
        link = self.db.get(ProductSupplier, (product.id, supplier.id))
        action = "product.supplier_updated"
        if link is None:
            link = ProductSupplier(product_id=product.id, supplier_id=supplier.id)
            self.db.add(link)
            action = "product.supplier_linked"
        link.supplier_sku = data.supplier_sku
        link.unit_cost = data.unit_cost
        link.lead_time_days = data.lead_time_days
        link.is_preferred = data.is_preferred
        self.db.flush()
        self.db.expire(product, ["supplier_links"])
        record_audit(
            self.db,
            actor=actor,
            action=action,
            entity_type="product",
            entity_id=product.id,
            changes=data.model_dump(),
        )
        _invalidate_catalog(self.db)
        return link

    def unlink_supplier(self, actor: User, product_id: int, supplier_id: int) -> None:
        product = self.get(product_id)
        result = self.db.execute(
            delete(ProductSupplier).where(
                ProductSupplier.product_id == product.id,
                ProductSupplier.supplier_id == supplier_id,
            )
        )
        if not getattr(result, "rowcount", 0):
            raise NotFoundError("This supplier is not linked to the product.")
        self.db.expire(product, ["supplier_links"])
        record_audit(
            self.db,
            actor=actor,
            action="product.supplier_unlinked",
            entity_type="product",
            entity_id=product.id,
            changes={"supplier_id": supplier_id},
        )
        _invalidate_catalog(self.db)


# --- Suppliers ---------------------------------------------------------------------------


class SupplierService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, supplier_id: int) -> Supplier:
        return get_or_404(self.db, Supplier, supplier_id, "Supplier")

    def create(self, actor: User, data: SupplierCreate) -> Supplier:
        if self.db.scalar(select(Supplier.id).where(Supplier.code == data.code)) is not None:
            raise ConflictError(f"A supplier with code '{data.code}' already exists.")
        values = data.model_dump()
        if values.get("email"):
            values["email"] = str(values["email"]).lower()
        supplier = Supplier(**values)
        self.db.add(supplier)
        self.db.flush()
        record_audit(
            self.db,
            actor=actor,
            action="supplier.created",
            entity_type="supplier",
            entity_id=supplier.id,
            changes=snapshot(supplier, SUPPLIER_AUDIT_FIELDS),
        )
        return supplier

    def update(self, actor: User, supplier_id: int, data: SupplierUpdate) -> Supplier:
        supplier = self.get(supplier_id)
        before = snapshot(supplier, SUPPLIER_AUDIT_FIELDS)
        values = data.model_dump(exclude_unset=True)
        if "name" in values and values["name"] is None:
            raise BusinessRuleError("Supplier name cannot be empty.")
        if values.get("email"):
            values["email"] = str(values["email"]).lower()
        for key, value in values.items():
            setattr(supplier, key, value)
        self.db.flush()
        changes = diff(before, snapshot(supplier, SUPPLIER_AUDIT_FIELDS))
        if changes:
            record_audit(
                self.db,
                actor=actor,
                action="supplier.updated",
                entity_type="supplier",
                entity_id=supplier.id,
                changes=changes,
            )
        return supplier

    def archive(self, actor: User, supplier_id: int) -> Supplier:
        supplier = self.get(supplier_id)
        if supplier.is_active:
            supplier.is_active = False
            self.db.flush()
            record_audit(
                self.db,
                actor=actor,
                action="supplier.archived",
                entity_type="supplier",
                entity_id=supplier.id,
                changes={"is_active": {"from": True, "to": False}},
            )
        return supplier

    def list_statement(self, *, q: str | None, is_active: bool | None) -> Select[tuple[Supplier]]:
        stmt = select(Supplier)
        if q:
            pattern = like_pattern(q)
            stmt = stmt.where(
                or_(
                    Supplier.name.ilike(pattern, escape="\\"),
                    Supplier.code.ilike(pattern, escape="\\"),
                )
            )
        if is_active is not None:
            stmt = stmt.where(Supplier.is_active.is_(is_active))
        return stmt

    def products_statement(self, supplier_id: int) -> Select[tuple[ProductSupplier]]:
        self.get(supplier_id)
        return select(ProductSupplier).where(ProductSupplier.supplier_id == supplier_id)

    def purchase_history_statement(self, supplier_id: int) -> Select[tuple[PurchaseOrder]]:
        self.get(supplier_id)
        return select(PurchaseOrder).where(PurchaseOrder.supplier_id == supplier_id)
