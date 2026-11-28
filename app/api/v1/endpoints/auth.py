from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm

from app.core.dependencies import CurrentAuth, CurrentUser, DbSession
from app.core.rate_limit import rate_limit
from app.schemas.auth import (
    LoginRequest,
    PasswordChangeRequest,
    ProfileUpdate,
    RefreshRequest,
    RegisterRequest,
    TokenPair,
)
from app.schemas.common import ERROR_RESPONSES
from app.schemas.user import UserRead
from app.services.audit_service import record_audit
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["Authentication"], responses=ERROR_RESPONSES)


def _client(request: Request) -> tuple[str | None, str | None]:
    return request.headers.get("user-agent"), request.client.host if request.client else None


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("register"))],
    summary="Self-register a staff account (only if ALLOW_PUBLIC_REGISTRATION=true)",
)
def register(data: RegisterRequest, db: DbSession) -> UserRead:
    user = AuthService(db).register(data)
    db.commit()
    return UserRead.model_validate(user)


@router.post(
    "/login",
    response_model=TokenPair,
    dependencies=[Depends(rate_limit("login"))],
    summary="Exchange email + password for an access/refresh token pair",
)
def login(data: LoginRequest, request: Request, db: DbSession) -> TokenPair:
    user_agent, ip = _client(request)
    tokens = AuthService(db).login(data.email, data.password, user_agent=user_agent, ip_address=ip)
    db.commit()
    return tokens


@router.post(
    "/token",
    response_model=TokenPair,
    dependencies=[Depends(rate_limit("login"))],
    summary="OAuth2 password flow (form data) - used by the Swagger 'Authorize' dialog",
)
def login_form(
    form: Annotated[OAuth2PasswordRequestForm, Depends()], request: Request, db: DbSession
) -> TokenPair:
    user_agent, ip = _client(request)
    tokens = AuthService(db).login(
        form.username, form.password, user_agent=user_agent, ip_address=ip
    )
    db.commit()
    return tokens


@router.post(
    "/refresh",
    response_model=TokenPair,
    dependencies=[Depends(rate_limit("refresh"))],
    summary="Rotate a refresh token and obtain a new access token",
)
def refresh(data: RefreshRequest, db: DbSession) -> TokenPair:
    tokens = AuthService(db).refresh(data.refresh_token)
    db.commit()
    return tokens


@router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Revoke the current session"
)
def logout(auth: CurrentAuth, db: DbSession) -> Response:
    AuthService(db).logout(auth.session)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke every session of the current user (all devices)",
)
def logout_all(user: CurrentUser, db: DbSession) -> Response:
    AuthService(db).revoke_all_sessions(user.id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserRead, summary="Current user profile")
def me(user: CurrentUser) -> UserRead:
    return UserRead.model_validate(user)


@router.patch("/me", response_model=UserRead, summary="Update own profile")
def update_me(data: ProfileUpdate, user: CurrentUser, db: DbSession) -> UserRead:
    if data.full_name != user.full_name:
        record_audit(
            db,
            actor=user,
            action="user.profile_updated",
            entity_type="user",
            entity_id=user.id,
            changes={"full_name": {"from": user.full_name, "to": data.full_name}},
        )
        user.full_name = data.full_name
        db.commit()
    return UserRead.model_validate(user)


@router.post(
    "/change-password",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit("change_password"))],
    summary="Change password (signs out every session)",
)
def change_password(data: PasswordChangeRequest, user: CurrentUser, db: DbSession) -> Response:
    AuthService(db).change_password(user, data)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
