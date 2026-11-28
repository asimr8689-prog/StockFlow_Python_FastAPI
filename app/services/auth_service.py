"""Authentication: registration, login, refresh-token rotation, logout, password change.

Token strategy
--------------
* Access token: short-lived JWT (default 15 min) carrying user id, role, ``token_version``
  and the login session id (``sid``).
* Refresh token: opaque random string, stored only as a SHA-256 hash, rotated on every use.
  Presenting an already-used refresh token is treated as theft: the whole session is revoked.
* Logout revokes the session, which immediately invalidates its access tokens because every
  request checks that the session is still active.
* Password change / role change / deactivation bump ``token_version`` so every outstanding
  access token for that user stops working.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, ConflictError, PermissionDeniedError
from app.core.logging import get_logger
from app.core.security import (
    create_access_token,
    dummy_password_hash,
    generate_refresh_token,
    hash_password,
    hash_token,
    password_needs_rehash,
    verify_password,
)
from app.models.enums import UserRole
from app.models.user import AuthSession, RefreshToken, User
from app.schemas.auth import PasswordChangeRequest, RegisterRequest, TokenPair
from app.services.audit_service import record_audit

logger = get_logger(__name__)

INVALID_CREDENTIALS = "Incorrect email or password."


def _now() -> datetime:
    return datetime.now(UTC)


class AuthService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.settings = get_settings()

    # --- Registration --------------------------------------------------------------------

    def register(self, data: RegisterRequest) -> User:
        """Public self-registration (disabled by default). Always creates a *staff* user;
        elevated roles can only be granted by an administrator."""
        if not self.settings.allow_public_registration:
            raise PermissionDeniedError(
                "Self-registration is disabled. Ask an administrator for an account."
            )
        if self.db.scalar(select(User.id).where(User.email == data.email)) is not None:
            raise ConflictError("An account with this email already exists.")
        user = User(
            email=data.email,
            full_name=data.full_name,
            hashed_password=hash_password(data.password),
            role=UserRole.STAFF,
            is_active=True,
        )
        self.db.add(user)
        self.db.flush()
        record_audit(
            self.db,
            actor=user,
            action="user.registered",
            entity_type="user",
            entity_id=user.id,
            changes={"email": user.email, "role": user.role},
        )
        return user

    # --- Login ---------------------------------------------------------------------------

    def authenticate(self, email: str, password: str) -> User:
        user = self.db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None:
            verify_password(password, dummy_password_hash())  # equalise response timing
            raise AuthenticationError(INVALID_CREDENTIALS)
        if not verify_password(password, user.hashed_password):
            raise AuthenticationError(INVALID_CREDENTIALS)
        if not user.is_active:
            raise AuthenticationError("This account has been deactivated.")
        if password_needs_rehash(user.hashed_password):
            user.hashed_password = hash_password(password)
        return user

    def login(
        self, email: str, password: str, *, user_agent: str | None, ip_address: str | None
    ) -> TokenPair:
        user = self.authenticate(email, password)
        session = AuthSession(
            id=uuid.uuid4(),
            user_id=user.id,
            expires_at=_now() + timedelta(days=self.settings.refresh_token_expire_days),
            user_agent=(user_agent or "")[:255] or None,
            ip_address=ip_address,
        )
        self.db.add(session)
        user.last_login_at = _now()
        self.db.flush()
        logger.info("user_logged_in", extra={"user_id": user.id})
        return self._issue_tokens(user, session)

    def _issue_tokens(self, user: User, session: AuthSession) -> TokenPair:
        refresh_token = generate_refresh_token()
        self.db.add(
            RefreshToken(
                session_id=session.id,
                token_hash=hash_token(refresh_token),
                expires_at=session.expires_at,
            )
        )
        access_token, expires_in = create_access_token(
            user_id=user.id,
            session_id=session.id,
            role=user.role.value,
            token_version=user.token_version,
        )
        return TokenPair(
            access_token=access_token, refresh_token=refresh_token, expires_in=expires_in
        )

    # --- Refresh -------------------------------------------------------------------------

    def refresh(self, raw_refresh_token: str) -> TokenPair:
        stmt = (
            select(RefreshToken)
            .where(RefreshToken.token_hash == hash_token(raw_refresh_token))
            .with_for_update(of=RefreshToken)
        )
        token = self.db.scalars(stmt).first()
        if token is None:
            raise AuthenticationError("Refresh token is invalid.")

        session = token.session
        if token.used_at is not None:
            # Re-use of a rotated token: assume it was stolen and kill the whole session.
            # Committed here on purpose: the request fails, but the revocation must persist.
            session.revoked_at = session.revoked_at or _now()
            self.db.commit()
            logger.warning("refresh_token_reuse_detected", extra={"session_id": str(session.id)})
            raise AuthenticationError("Refresh token has already been used.")
        if session.revoked_at is not None or token.expires_at <= _now():
            raise AuthenticationError("Refresh token has expired or been revoked.")

        user = self.db.get(User, session.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("User is inactive or no longer exists.")

        token.used_at = _now()
        self.db.flush()
        return self._issue_tokens(user, session)

    # --- Logout / sessions ---------------------------------------------------------------

    def logout(self, session: AuthSession) -> None:
        if session.revoked_at is None:
            session.revoked_at = _now()

    def revoke_all_sessions(self, user_id: int) -> None:
        self.db.execute(
            update(AuthSession)
            .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=_now())
        )

    def change_password(self, user: User, data: PasswordChangeRequest) -> None:
        if not verify_password(data.current_password, user.hashed_password):
            raise AuthenticationError("Current password is incorrect.")
        if data.current_password == data.new_password:
            raise ConflictError("The new password must be different from the current one.")
        user.hashed_password = hash_password(data.new_password)
        user.token_version += 1
        self.revoke_all_sessions(user.id)
        record_audit(
            self.db,
            actor=user,
            action="user.password_changed",
            entity_type="user",
            entity_id=user.id,
        )
