"""Domain exceptions.

Services raise these; the handlers in ``app.core.error_handlers`` turn them into the
consistent JSON error envelope. Messages must never contain secrets or internals.
"""

from typing import Any


class AppError(Exception):
    status_code: int = 400
    code: str = "bad_request"
    default_message: str = "The request could not be processed."

    def __init__(
        self,
        message: str | None = None,
        *,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.details = details
        self.headers = headers
        super().__init__(self.message)


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"
    default_message = "The requested resource was not found."


class ConflictError(AppError):
    status_code = 409
    code = "conflict"
    default_message = "The request conflicts with the current state of the resource."


class BusinessRuleError(AppError):
    status_code = 422
    code = "business_rule_violation"
    default_message = "The request violates a business rule."


class InsufficientStockError(ConflictError):
    code = "insufficient_stock"
    default_message = "Insufficient stock to complete the operation."


class InvalidStateTransitionError(ConflictError):
    code = "invalid_state_transition"
    default_message = "The requested status change is not allowed."


class AuthenticationError(AppError):
    status_code = 401
    code = "not_authenticated"
    default_message = "Authentication credentials were missing or invalid."

    def __init__(self, message: str | None = None, *, details: Any = None) -> None:
        super().__init__(message, details=details, headers={"WWW-Authenticate": "Bearer"})


class PermissionDeniedError(AppError):
    status_code = 403
    code = "forbidden"
    default_message = "You do not have permission to perform this action."


class RateLimitExceededError(AppError):
    status_code = 429
    code = "rate_limited"
    default_message = "Too many requests. Please try again later."

    def __init__(self, retry_after: int) -> None:
        super().__init__(headers={"Retry-After": str(retry_after)})
