import re
from datetime import datetime
from typing import Annotated

from pydantic import EmailStr, Field, StringConstraints, field_validator

from app.models.enums import UserRole
from app.schemas.common import CodedRef, ORMModel, StrictInput

FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
PASSWORD_MIN_LENGTH = 12


def validate_password_strength(value: str) -> str:
    if len(value) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters long")
    if len(value) > 128:
        raise ValueError("Password must be at most 128 characters long")
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise ValueError("Password must contain at least one letter and one digit")
    return value


class _EmailNormalizer(StrictInput):
    @field_validator("email", mode="after", check_fields=False)
    @classmethod
    def _lower_email(cls, value: str) -> str:
        return value.strip().lower()


class UserCreate(_EmailNormalizer):
    email: EmailStr
    full_name: FullName
    password: str = Field(min_length=1, max_length=128)
    role: UserRole = UserRole.STAFF
    warehouse_ids: list[int] = Field(default_factory=list, max_length=50)

    @field_validator("password")
    @classmethod
    def _strong_password(cls, value: str) -> str:
        return validate_password_strength(value)


class UserUpdate(StrictInput):
    full_name: FullName | None = None
    role: UserRole | None = None
    is_active: bool | None = None


class UserWarehousesUpdate(StrictInput):
    warehouse_ids: list[int] = Field(max_length=50)


class UserRead(ORMModel):
    id: int
    email: str
    full_name: str
    role: UserRole
    is_active: bool
    warehouses: list[CodedRef]
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


class UserBrief(ORMModel):
    id: int
    full_name: str
    email: str
