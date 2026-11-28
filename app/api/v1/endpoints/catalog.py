"""Categories, products and suppliers."""

from hashlib import sha256
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status

from app.core.cache import CATALOG_NAMESPACE, build_key, cache_get_json, cache_set_json
from app.core.dependencies import DbSession, require_permission
from app.core.permissions import Permission
from app.models.catalog import Category, Product, ProductSupplier, Supplier
from app.models.purchase_order import PurchaseOrder
from app.models.user import User
from app.schemas.catalog import (
    CategoryCreate,
    CategoryRead,
    CategoryUpdate,
    ProductCreate,
    ProductDetail,
    ProductRead,
    ProductSupplierLink,
    ProductSupplierRead,
    ProductUpdate,
    SupplierCreate,
    SupplierProductRead,
    SupplierRead,
    SupplierUpdate,
)
from app.schemas.common import ERROR_RESPONSES, Page
from app.schemas.purchase_order import POSummaryRead
from app.services.catalog_service import CategoryService, ProductService, SupplierService
from app.utils.pagination import PageParams, apply_sort, page_params, paginate

Pagination = Annotated[PageParams, Depends(page_params)]
SortParam = Annotated[
    str | None, Query(max_length=60, description="Field name, prefix '-' for descending")
]
SearchParam = Annotated[str | None, Query(max_length=100, description="Case-insensitive search")]

# =========================================================================================
# Categories
# =========================================================================================

categories = APIRouter(prefix="/categories", tags=["Categories"], responses=ERROR_RESPONSES)
CategoryReader = Annotated[User, Depends(require_permission(Permission.CATEGORIES_READ))]
CategoryManager = Annotated[User, Depends(require_permission(Permission.CATEGORIES_MANAGE))]


@categories.post("", response_model=CategoryRead, status_code=status.HTTP_201_CREATED)
def create_category(data: CategoryCreate, user: CategoryManager, db: DbSession) -> CategoryRead:
    category = CategoryService(db).create(user, data)
    db.commit()
    return CategoryRead.model_validate(category)


@categories.get("", response_model=Page[CategoryRead], summary="List categories (cached)")
def list_categories(
    user: CategoryReader,
    db: DbSession,
    params: Pagination,
    q: SearchParam = None,
    sort: SortParam = None,
) -> dict[str, Any]:
    key = build_key((CATALOG_NAMESPACE,), f"categories:{q}:{sort}:{params.page}:{params.page_size}")
    cached = cache_get_json(key)
    if cached is not None:
        return dict(cached)
    stmt = apply_sort(
        CategoryService(db).list_statement(q),
        sort,
        {"name": Category.name, "created_at": Category.created_at},
        "name",
        Category.id,
    )
    result = paginate(db, stmt, params)
    body = result.as_dict(
        [CategoryRead.model_validate(c).model_dump(mode="json") for c in result.items]
    )
    cache_set_json(key, body)
    return body


@categories.get("/{category_id}", response_model=CategoryRead)
def get_category(category_id: int, user: CategoryReader, db: DbSession) -> CategoryRead:
    return CategoryRead.model_validate(CategoryService(db).get(category_id))


@categories.patch("/{category_id}", response_model=CategoryRead)
def update_category(
    category_id: int, data: CategoryUpdate, user: CategoryManager, db: DbSession
) -> CategoryRead:
    category = CategoryService(db).update(user, category_id, data)
    db.commit()
    return CategoryRead.model_validate(category)


@categories.delete(
    "/{category_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a category (409 if products still use it)",
)
def delete_category(category_id: int, user: CategoryManager, db: DbSession) -> Response:
    CategoryService(db).delete(user, category_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# =========================================================================================
# Products
# =========================================================================================

products = APIRouter(prefix="/products", tags=["Products"], responses=ERROR_RESPONSES)
ProductReader = Annotated[User, Depends(require_permission(Permission.PRODUCTS_READ))]
ProductManager = Annotated[User, Depends(require_permission(Permission.PRODUCTS_MANAGE))]
PRODUCT_SORT = {
    "name": Product.name,
    "sku": Product.sku,
    "created_at": Product.created_at,
    "cost_price": Product.cost_price,
    "selling_price": Product.selling_price,
    "reorder_level": Product.reorder_level,
}


@products.post("", response_model=ProductDetail, status_code=status.HTTP_201_CREATED)
def create_product(data: ProductCreate, user: ProductManager, db: DbSession) -> ProductDetail:
    product = ProductService(db).create(user, data)
    db.commit()
    return ProductDetail.model_validate(product)


@products.get(
    "",
    response_model=Page[ProductRead],
    summary="List / search / filter products (cached, invalidated on any catalog change)",
)
def list_products(
    user: ProductReader,
    db: DbSession,
    params: Pagination,
    q: SearchParam = None,
    category_id: int | None = None,
    supplier_id: int | None = None,
    is_active: Annotated[
        bool | None, Query(description="Defaults to active products only; pass false for archived")
    ] = True,
    sort: SortParam = None,
) -> dict[str, Any]:
    fingerprint = sha256(
        f"{q}|{category_id}|{supplier_id}|{is_active}|{sort}|{params.page}|{params.page_size}".encode()
    ).hexdigest()[:32]
    key = build_key((CATALOG_NAMESPACE,), f"products:list:{fingerprint}")
    cached = cache_get_json(key)
    if cached is not None:
        return dict(cached)
    stmt = ProductService(db).list_statement(
        q=q, category_id=category_id, supplier_id=supplier_id, is_active=is_active
    )
    stmt = apply_sort(stmt, sort, PRODUCT_SORT, "name", Product.id)
    result = paginate(db, stmt, params)
    body = result.as_dict(
        [ProductRead.model_validate(p).model_dump(mode="json") for p in result.items]
    )
    cache_set_json(key, body)
    return body


@products.get("/{product_id}", response_model=ProductDetail, summary="Product details (cached)")
def get_product(product_id: int, user: ProductReader, db: DbSession) -> dict[str, Any]:
    key = build_key((CATALOG_NAMESPACE,), f"products:detail:{product_id}")
    cached = cache_get_json(key)
    if cached is not None:
        return dict(cached)
    body = ProductDetail.model_validate(ProductService(db).get(product_id)).model_dump(mode="json")
    cache_set_json(key, body)
    return body


@products.patch("/{product_id}", response_model=ProductDetail)
def update_product(
    product_id: int, data: ProductUpdate, user: ProductManager, db: DbSession
) -> ProductDetail:
    product = ProductService(db).update(user, product_id, data)
    db.commit()
    return ProductDetail.model_validate(product)


@products.delete(
    "/{product_id}",
    response_model=ProductDetail,
    summary="Archive a product (soft delete; history is preserved)",
)
def archive_product(product_id: int, user: ProductManager, db: DbSession) -> ProductDetail:
    product = ProductService(db).archive(user, product_id)
    db.commit()
    return ProductDetail.model_validate(product)


@products.put(
    "/{product_id}/suppliers",
    response_model=ProductSupplierRead,
    summary="Link a supplier to a product (or update the link terms)",
)
def link_supplier(
    product_id: int, data: ProductSupplierLink, user: ProductManager, db: DbSession
) -> ProductSupplierRead:
    link = ProductService(db).link_supplier(user, product_id, data)
    db.commit()
    return ProductSupplierRead.model_validate(link)


@products.delete("/{product_id}/suppliers/{supplier_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink_supplier(
    product_id: int, supplier_id: int, user: ProductManager, db: DbSession
) -> Response:
    ProductService(db).unlink_supplier(user, product_id, supplier_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# =========================================================================================
# Suppliers
# =========================================================================================

suppliers = APIRouter(prefix="/suppliers", tags=["Suppliers"], responses=ERROR_RESPONSES)
SupplierReader = Annotated[User, Depends(require_permission(Permission.SUPPLIERS_READ))]
SupplierManager = Annotated[User, Depends(require_permission(Permission.SUPPLIERS_MANAGE))]


@suppliers.post("", response_model=SupplierRead, status_code=status.HTTP_201_CREATED)
def create_supplier(data: SupplierCreate, user: SupplierManager, db: DbSession) -> SupplierRead:
    supplier = SupplierService(db).create(user, data)
    db.commit()
    return SupplierRead.model_validate(supplier)


@suppliers.get("", response_model=Page[SupplierRead])
def list_suppliers(
    user: SupplierReader,
    db: DbSession,
    params: Pagination,
    q: SearchParam = None,
    is_active: bool | None = None,
    sort: SortParam = None,
) -> dict[str, Any]:
    stmt = apply_sort(
        SupplierService(db).list_statement(q=q, is_active=is_active),
        sort,
        {"name": Supplier.name, "code": Supplier.code, "created_at": Supplier.created_at},
        "name",
        Supplier.id,
    )
    result = paginate(db, stmt, params)
    return result.as_dict([SupplierRead.model_validate(s) for s in result.items])


@suppliers.get("/{supplier_id}", response_model=SupplierRead)
def get_supplier(supplier_id: int, user: SupplierReader, db: DbSession) -> SupplierRead:
    return SupplierRead.model_validate(SupplierService(db).get(supplier_id))


@suppliers.patch("/{supplier_id}", response_model=SupplierRead)
def update_supplier(
    supplier_id: int, data: SupplierUpdate, user: SupplierManager, db: DbSession
) -> SupplierRead:
    supplier = SupplierService(db).update(user, supplier_id, data)
    db.commit()
    return SupplierRead.model_validate(supplier)


@suppliers.delete("/{supplier_id}", response_model=SupplierRead, summary="Archive a supplier")
def archive_supplier(supplier_id: int, user: SupplierManager, db: DbSession) -> SupplierRead:
    supplier = SupplierService(db).archive(user, supplier_id)
    db.commit()
    return SupplierRead.model_validate(supplier)


@suppliers.get(
    "/{supplier_id}/products",
    response_model=Page[SupplierProductRead],
    summary="Products this supplier can supply",
)
def supplier_products(
    supplier_id: int, user: SupplierReader, db: DbSession, params: Pagination
) -> dict[str, Any]:
    stmt = SupplierService(db).products_statement(supplier_id)
    result = paginate(db, stmt.order_by(ProductSupplier.product_id), params)
    return result.as_dict([SupplierProductRead.model_validate(link) for link in result.items])


@suppliers.get(
    "/{supplier_id}/purchase-orders",
    response_model=Page[POSummaryRead],
    summary="Purchase history with this supplier",
)
def supplier_purchase_history(
    supplier_id: int,
    user: Annotated[User, Depends(require_permission(Permission.PURCHASE_ORDERS_READ))],
    db: DbSession,
    params: Pagination,
) -> dict[str, Any]:
    stmt = SupplierService(db).purchase_history_statement(supplier_id)
    result = paginate(db, stmt.order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id), params)
    return result.as_dict([POSummaryRead.model_validate(po) for po in result.items])
