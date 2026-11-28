"""Pagination, sorting and search helpers shared by list endpoints."""

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Any

from fastapi import Query
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.exceptions import AppError

MAX_PAGE_SIZE = 100


@dataclass(frozen=True)
class PageParams:
    page: int = 1
    page_size: int = 20

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


def page_params(
    page: Annotated[int, Query(ge=1, le=100_000, description="1-based page number")] = 1,
    page_size: Annotated[
        int, Query(ge=1, le=MAX_PAGE_SIZE, description="Items per page (max 100)")
    ] = 20,
) -> PageParams:
    return PageParams(page=page, page_size=page_size)


@dataclass(frozen=True)
class PageResult[T]:
    items: list[T]
    total: int
    page: int
    page_size: int

    @property
    def pages(self) -> int:
        return math.ceil(self.total / self.page_size) if self.total else 0

    def as_dict(self, items: list[Any]) -> dict[str, Any]:
        return {
            "items": items,
            "total": self.total,
            "page": self.page,
            "page_size": self.page_size,
            "pages": self.pages,
        }


def paginate(db: Session, stmt: Select[Any], params: PageParams) -> PageResult[Any]:
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    items = list(db.scalars(stmt.limit(params.page_size).offset(params.offset)).all())
    return PageResult(items=items, total=int(total), page=params.page, page_size=params.page_size)


class InvalidSortError(AppError):
    status_code = 422
    code = "invalid_sort"


def apply_sort(
    stmt: Select[Any],
    sort: str | None,
    allowed: dict[str, ColumnElement[Any] | Any],
    default: str,
    tiebreaker: Any,
) -> Select[Any]:
    """``sort`` is a comma-separated list of fields; prefix with ``-`` for descending.

    Only whitelisted fields are accepted, so user input never reaches SQL directly.
    """
    fields = [part.strip() for part in (sort or default).split(",") if part.strip()]
    clauses = []
    for field in fields[:3]:
        descending = field.startswith("-")
        name = field.lstrip("-+")
        column = allowed.get(name)
        if column is None:
            raise InvalidSortError(
                f"Cannot sort by '{name}'.", details={"allowed": sorted(allowed)}
            )
        clauses.append(column.desc() if descending else column.asc())
    clauses.append(tiebreaker)
    return stmt.order_by(*clauses)


def like_pattern(term: str) -> str:
    """Escape LIKE wildcards so a search for '50%' matches literally."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def date_range_bounds(
    date_from: date | None, date_to: date | None
) -> tuple[datetime | None, datetime | None]:
    """Inclusive calendar-day range -> half-open UTC datetime range ``[start, end)``."""
    if date_from and date_to and date_from > date_to:
        raise AppError("date_from must be on or before date_to.")
    start = datetime.combine(date_from, time.min, tzinfo=UTC) if date_from else None
    end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC) if date_to else None
    return start, end
