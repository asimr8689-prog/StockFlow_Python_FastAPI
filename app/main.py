"""Application factory and ASGI entry point (``uvicorn app.main:app``)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.endpoints import health
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.error_handlers import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.db.session import engine
from app.middleware.body_size import BodySizeLimitMiddleware
from app.middleware.request_context import RequestContextMiddleware

DESCRIPTION = """
**StockFlow** is an inventory and warehouse management REST API.

* Authenticate with `POST /api/v1/auth/login` (or the **Authorize** button) and send
  `Authorization: Bearer <access_token>`.
* Roles: `admin`, `inventory_manager`, `staff` — permissions are enforced server-side.
* Errors share one envelope: `{"error": {"code", "message", "details", "request_id"}}`.
* Sensitive POSTs (`/inventory/transfers`, `/purchase-orders/{id}/receive`) accept an
  `Idempotency-Key` header.
"""


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    get_logger(__name__).info(
        "application_started",
        extra={"environment": settings.environment, "version": settings.app_version},
    )
    yield
    engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)

    app = FastAPI(
        title=f"{settings.app_name} API",
        version=settings.app_version,
        description=DESCRIPTION,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url=f"{settings.api_v1_prefix}/openapi.json",
        lifespan=lifespan,
        debug=settings.debug,
    )

    register_exception_handlers(app)

    # Middleware order: the last added runs first (outermost).
    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
            expose_headers=["X-Request-ID", "Retry-After", "Idempotent-Replayed"],
        )
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_body_bytes)
    app.add_middleware(RequestContextMiddleware)

    app.include_router(api_router, prefix=settings.api_v1_prefix)
    # Unversioned probes for load balancers / Docker health checks.
    app.include_router(health.router, include_in_schema=False)
    return app


app = create_app()
