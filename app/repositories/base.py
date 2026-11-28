"""Generic data-access helpers shared by the repositories."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError


def get_or_404[ModelT](db: Session, model: type[ModelT], entity_id: Any, label: str) -> ModelT:
    instance = db.get(model, entity_id)
    if instance is None:
        raise NotFoundError(f"{label} {entity_id} was not found.")
    return instance


def get_for_update_or_404[ModelT](
    db: Session, model: type[ModelT], entity_id: Any, label: str
) -> ModelT:
    """Load a row with ``SELECT ... FOR UPDATE`` (refreshing any cached identity)."""
    stmt = (
        select(model)
        .where(model.id == entity_id)  # type: ignore[attr-defined]
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    instance = db.scalars(stmt).first()
    if instance is None:
        raise NotFoundError(f"{label} {entity_id} was not found.")
    return instance


def exists(db: Session, stmt: Any) -> bool:
    return db.scalar(select(stmt.exists())) is True
