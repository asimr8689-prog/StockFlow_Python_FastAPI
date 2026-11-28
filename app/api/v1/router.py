from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    catalog,
    health,
    inventory,
    purchase_orders,
    reports,
    users,
    warehouses,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(catalog.categories)
api_router.include_router(catalog.products)
api_router.include_router(catalog.suppliers)
api_router.include_router(warehouses.router)
api_router.include_router(inventory.router)
api_router.include_router(purchase_orders.router)
api_router.include_router(reports.router)
api_router.include_router(reports.audit_router)
