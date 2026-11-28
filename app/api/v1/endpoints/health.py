from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.cache import get_cache
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import SessionLocal

router = APIRouter(tags=["Health"])
logger = get_logger(__name__)


@router.get("/health", summary="Liveness: the process is up")
def health() -> dict[str, str]:
    settings = get_settings()
    return {"status": "ok", "service": settings.app_name, "version": settings.app_version}


@router.get(
    "/health/ready",
    summary="Readiness: database (required) and Redis (optional, degrades gracefully)",
    responses={503: {"description": "Database unavailable"}},
)
def readiness() -> JSONResponse:
    settings = get_settings()
    checks: dict[str, Any] = {}
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        logger.exception("readiness_database_failed")
        checks["database"] = "unavailable"

    if settings.cache_backend == "none":
        checks["redis"] = "disabled"
    else:
        checks["redis"] = "ok" if get_cache().ping() else "unavailable"

    if checks["database"] != "ok":
        overall, code = "unavailable", 503
    elif checks["redis"] == "unavailable":
        overall, code = "degraded", 200
    else:
        overall, code = "ok", 200
    return JSONResponse(status_code=code, content={"status": overall, "checks": checks})
