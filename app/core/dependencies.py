"""FastAPI dependencies: database session, authentication and permission checks."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.exceptions import AuthenticationError, PermissionDeniedError
from app.core.logging import user_id_ctx
from app.core.permissions import Permission, has_permission
from app.core.security import AccessTokenClaims, decode_access_token
from app.db.session import get_db
from app.models.user import AuthSession, User

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/api/v1/auth/token",
    auto_error=False,
    description="Use /auth/login (JSON) or the Swagger 'Authorize' button (form login).",
)

DbSession = Annotated[Session, Depends(get_db)]


class AuthContext:
    """The authenticated user plus the session the access token belongs to."""

    def __init__(self, user: User, session: AuthSession, claims: AccessTokenClaims) -> None:
        self.user = user
        self.session = session
        self.claims = claims


def get_auth_context(
    db: DbSession, token: Annotated[str | None, Depends(oauth2_scheme)]
) -> AuthContext:
    if not token:
        raise AuthenticationError("Not authenticated.")
    claims = decode_access_token(token)

    user = db.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("User is inactive or no longer exists.")
    if user.token_version != claims.token_version:
        raise AuthenticationError("Access token has been revoked. Please sign in again.")

    session = db.get(AuthSession, claims.session_id)
    if (
        session is None
        or session.user_id != user.id
        or session.revoked_at is not None
        or session.expires_at <= datetime.now(UTC)
    ):
        raise AuthenticationError("Session has ended. Please sign in again.")

    user_id_ctx.set(user.id)
    return AuthContext(user=user, session=session, claims=claims)


def get_current_user(context: Annotated[AuthContext, Depends(get_auth_context)]) -> User:
    return context.user


CurrentAuth = Annotated[AuthContext, Depends(get_auth_context)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def require_permission(permission: Permission) -> Callable[[User], User]:
    """Dependency factory: ``user: Annotated[User, Depends(require_permission(...))]``."""

    def dependency(user: CurrentUser) -> User:
        if not has_permission(user.role, permission):
            raise PermissionDeniedError()
        return user

    dependency.__name__ = f"require_{permission.value.replace(':', '_')}"
    return dependency
