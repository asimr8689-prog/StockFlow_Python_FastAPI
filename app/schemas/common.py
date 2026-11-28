from decimal import Decimal
from typing import Annotated, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
OptionalNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Code = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_upper=True, min_length=2, max_length=32, pattern=r"^[A-Z0-9_-]+$"
    ),
]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class StrictInput(BaseModel):
    """Request bodies reject unknown fields, so typos (e.g. ``"rol"``) fail loudly."""

    model_config = ConfigDict(extra="forbid")


T = TypeVar("T")


class Page(BaseModel, Generic[T]):  # noqa: UP046 - explicit Generic for broad pydantic support
    items: list[T]
    total: int
    page: int
    page_size: int
    pages: int


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: object | None = None
    request_id: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


class RefSummary(ORMModel):
    id: int
    name: str


class CodedRef(ORMModel):
    id: int
    code: str
    name: str


ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorResponse, "description": "Missing, invalid or expired token"},
    403: {"model": ErrorResponse, "description": "Insufficient permissions"},
    422: {"model": ErrorResponse, "description": "Validation error"},
}

PositiveQty = Annotated[int, Field(gt=0, le=1_000_000)]
NonNegativeQty = Annotated[int, Field(ge=0, le=1_000_000)]
