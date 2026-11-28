from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import AuthSession, User
from app.models.enums import UserRole
from tests import factories

API = "/api/v1"


def _login(client: TestClient, email: str, password: str = factories.DEFAULT_PASSWORD):  # type: ignore[no-untyped-def]
    return client.post(f"{API}/auth/login", json={"email": email, "password": password})


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- registration -------------------------------------------------------------------------


def test_register_creates_staff_user_without_leaking_password(client: TestClient) -> None:
    response = client.post(
        f"{API}/auth/register",
        json={
            "email": "New.User@Example.com",
            "full_name": "New User",
            "password": "Str0ng-Pass-1",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["email"] == "new.user@example.com"
    assert body["role"] == "staff"
    assert "password" not in response.text
    assert "hashed_password" not in body


def test_register_rejects_duplicate_email(client: TestClient, admin: User) -> None:
    response = client.post(
        f"{API}/auth/register",
        json={"email": "ADMIN@example.com", "full_name": "Dup", "password": "Str0ng-Pass-1"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


def test_register_cannot_choose_role(client: TestClient) -> None:
    response = client.post(
        f"{API}/auth/register",
        json={
            "email": "sneaky@example.com",
            "full_name": "Sneaky",
            "password": "Str0ng-Pass-1",
            "role": "admin",
        },
    )
    assert response.status_code == 422


def test_register_can_be_disabled(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "allow_public_registration", False)
    response = client.post(
        f"{API}/auth/register",
        json={"email": "x@example.com", "full_name": "X", "password": "Str0ng-Pass-1"},
    )
    assert response.status_code == 403


def test_validation_errors_never_echo_the_password(client: TestClient) -> None:
    response = client.post(
        f"{API}/auth/register",
        json={"email": "bad", "full_name": "X", "password": "MySecretValue99"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert "MySecretValue99" not in response.text


# --- login --------------------------------------------------------------------------------


def test_login_success_returns_token_pair_and_me_works(client: TestClient, admin: User) -> None:
    response = _login(client, "admin@example.com")
    assert response.status_code == 200, response.text
    tokens = response.json()
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] > 0
    me = client.get(f"{API}/auth/me", headers=_bearer(tokens["access_token"]))
    assert me.status_code == 200
    assert me.json()["role"] == "admin"


def test_swagger_form_login(client: TestClient, admin: User) -> None:
    response = client.post(
        f"{API}/auth/token",
        data={"username": "admin@example.com", "password": factories.DEFAULT_PASSWORD},
    )
    assert response.status_code == 200
    assert "access_token" in response.json()


@pytest.mark.parametrize(
    ("email", "password"),
    [("admin@example.com", "Wrong-Passw0rd"), ("nobody@example.com", "Wrong-Passw0rd")],
)
def test_invalid_credentials_get_identical_401(
    client: TestClient, admin: User, email: str, password: str
) -> None:
    response = _login(client, email, password)
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Incorrect email or password."
    assert response.headers["www-authenticate"] == "Bearer"


def test_inactive_user_cannot_log_in(client: TestClient, db: Session) -> None:
    factories.create_user(db, "gone@example.com", UserRole.STAFF, is_active=False)
    assert _login(client, "gone@example.com").status_code == 401


# --- token validation ---------------------------------------------------------------------


def test_missing_token_is_401(client: TestClient) -> None:
    response = client.get(f"{API}/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"


def test_garbage_token_is_401(client: TestClient) -> None:
    assert client.get(f"{API}/auth/me", headers=_bearer("not.a.jwt")).status_code == 401


def test_expired_token_is_401(client: TestClient, db: Session, admin: User) -> None:
    settings = get_settings()
    session = AuthSession(user_id=admin.id, expires_at=datetime.now(UTC) + timedelta(days=1))
    db.add(session)
    db.commit()
    past = datetime.now(UTC) - timedelta(hours=1)
    token = jwt.encode(
        {
            "sub": str(admin.id),
            "sid": str(session.id),
            "role": "admin",
            "ver": 0,
            "type": "access",
            "jti": "x",
            "iss": settings.jwt_issuer,
            "iat": past - timedelta(minutes=15),
            "exp": past,
        },
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    response = client.get(f"{API}/auth/me", headers=_bearer(token))
    assert response.status_code == 401
    assert "expired" in response.json()["error"]["message"]


def test_token_of_deactivated_user_stops_working(
    client: TestClient, db: Session, staff: User, staff_headers: dict[str, str]
) -> None:
    staff.is_active = False
    db.commit()
    assert client.get(f"{API}/auth/me", headers=staff_headers).status_code == 401


# --- refresh / logout ---------------------------------------------------------------------


def test_refresh_rotates_tokens_and_detects_reuse(client: TestClient, admin: User) -> None:
    first = _login(client, "admin@example.com").json()

    rotated = client.post(f"{API}/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert rotated.status_code == 200
    second = rotated.json()
    assert second["refresh_token"] != first["refresh_token"]
    assert client.get(f"{API}/auth/me", headers=_bearer(second["access_token"])).status_code == 200

    # Re-using the old refresh token is treated as theft: the whole session is revoked.
    reuse = client.post(f"{API}/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert reuse.status_code == 401
    assert client.get(f"{API}/auth/me", headers=_bearer(second["access_token"])).status_code == 401
    again = client.post(f"{API}/auth/refresh", json={"refresh_token": second["refresh_token"]})
    assert again.status_code == 401


def test_unknown_refresh_token_is_rejected(client: TestClient) -> None:
    response = client.post(f"{API}/auth/refresh", json={"refresh_token": "x" * 64})
    assert response.status_code == 401


def test_logout_revokes_access_and_refresh_tokens(client: TestClient, admin: User) -> None:
    tokens = _login(client, "admin@example.com").json()
    headers = _bearer(tokens["access_token"])
    assert client.post(f"{API}/auth/logout", headers=headers).status_code == 204
    assert client.get(f"{API}/auth/me", headers=headers).status_code == 401
    refresh = client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refresh.status_code == 401


def test_change_password_signs_out_everywhere(client: TestClient, db: Session, admin: User) -> None:
    tokens = _login(client, "admin@example.com").json()
    headers = _bearer(tokens["access_token"])
    response = client.post(
        f"{API}/auth/change-password",
        headers=headers,
        json={"current_password": factories.DEFAULT_PASSWORD, "new_password": "Brand-New-Pass-2"},
    )
    assert response.status_code == 204
    assert client.get(f"{API}/auth/me", headers=headers).status_code == 401
    assert _login(client, "admin@example.com").status_code == 401
    assert _login(client, "admin@example.com", "Brand-New-Pass-2").status_code == 200
    revoked = db.scalars(select(AuthSession).where(AuthSession.user_id == admin.id)).all()
    assert any(s.revoked_at is not None for s in revoked)


def test_change_password_requires_current_password(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.post(
        f"{API}/auth/change-password",
        headers=admin_headers,
        json={"current_password": "Wrong-Passw0rd", "new_password": "Brand-New-Pass-2"},
    )
    assert response.status_code == 401


def test_update_own_profile(client: TestClient, staff_headers: dict[str, str]) -> None:
    response = client.patch(
        f"{API}/auth/me", headers=staff_headers, json={"full_name": "Renamed Person"}
    )
    assert response.status_code == 200
    assert response.json()["full_name"] == "Renamed Person"


# --- rate limiting ------------------------------------------------------------------------


def test_login_is_rate_limited(
    client: TestClient, admin: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "auth_rate_limit_requests", 3)
    monkeypatch.setattr(settings, "auth_rate_limit_window_seconds", 3600)
    statuses = [_login(client, "admin@example.com", "Wrong-Passw0rd").status_code for _ in range(4)]
    assert statuses[:3] == [401, 401, 401]
    assert statuses[3] == 429
    limited = _login(client, "admin@example.com")
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1
