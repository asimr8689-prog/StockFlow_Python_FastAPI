from pydantic import EmailStr, Field, field_validator

from app.schemas.common import StrictInput
from app.schemas.user import FullName, validate_password_strength


class RegisterRequest(StrictInput):
    email: EmailStr
    full_name: FullName
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("password")
    @classmethod
    def _strong(cls, value: str) -> str:
        return validate_password_strength(value)


class LoginRequest(StrictInput):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.strip().lower()


class RefreshRequest(StrictInput):
    refresh_token: str = Field(min_length=20, max_length=200)


class TokenPair(StrictInput):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_in: int = Field(description="Access token lifetime in seconds")


class PasswordChangeRequest(StrictInput):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _strong(cls, value: str) -> str:
        return validate_password_strength(value)


class ProfileUpdate(StrictInput):
    full_name: FullName
