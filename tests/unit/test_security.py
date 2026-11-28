import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError
from app.core.security import (
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    verify_password,
)


def test_password_hash_roundtrip_uses_argon2id() -> None:
    hashed = hash_password("Correct-Horse-9")
    assert hashed.startswith("$argon2id$")
    assert hashed != "Correct-Horse-9"
    assert verify_password("Correct-Horse-9", hashed)


def test_wrong_password_and_garbage_hash_are_rejected() -> None:
    hashed = hash_password("Correct-Horse-9")
    assert not verify_password("wrong-password-1", hashed)
    assert not verify_password("anything", "not-a-valid-hash")


def test_access_token_roundtrip() -> None:
    session_id = uuid.uuid4()
    token, expires_in = create_access_token(
        user_id=42, session_id=session_id, role="staff", token_version=3
    )
    claims = decode_access_token(token)
    assert claims.user_id == 42
    assert claims.session_id == session_id
    assert claims.role == "staff"
    assert claims.token_version == 3
    assert expires_in == get_settings().access_token_expire_minutes * 60


def _encode(payload: dict[str, object], secret: str | None = None) -> str:
    settings = get_settings()
    return jwt.encode(
        payload,
        secret or settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )


def _base_payload(**overrides: object) -> dict[str, object]:
    now = datetime.now(UTC)
    payload: dict[str, object] = {
        "sub": "1",
        "sid": str(uuid.uuid4()),
        "role": "admin",
        "ver": 0,
        "type": "access",
        "jti": "abc",
        "iss": get_settings().jwt_issuer,
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    payload.update(overrides)
    return payload


def test_expired_token_is_rejected() -> None:
    past = datetime.now(UTC) - timedelta(minutes=10)
    token = _encode(_base_payload(iat=past - timedelta(minutes=5), exp=past))
    with pytest.raises(AuthenticationError, match="expired"):
        decode_access_token(token)


def test_token_signed_with_other_key_is_rejected() -> None:
    token = _encode(_base_payload(), secret="another-secret-key-that-is-long-enough-xx")
    with pytest.raises(AuthenticationError):
        decode_access_token(token)


@pytest.mark.parametrize(
    "overrides",
    [
        {"type": "refresh"},
        {"iss": "someone-else"},
        {"sub": "not-a-number"},
        {"sid": "not-a-uuid"},
    ],
)
def test_tampered_claims_are_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(AuthenticationError):
        decode_access_token(_encode(_base_payload(**overrides)))


def test_token_missing_required_claim_is_rejected() -> None:
    payload = _base_payload()
    del payload["sid"]
    with pytest.raises(AuthenticationError):
        decode_access_token(_encode(payload))


def test_none_algorithm_is_rejected() -> None:
    token = jwt.encode(_base_payload(), key=None, algorithm="none")  # type: ignore[arg-type]
    with pytest.raises(AuthenticationError):
        decode_access_token(token)


def test_refresh_tokens_are_random_and_only_hash_is_stable() -> None:
    first, second = generate_refresh_token(), generate_refresh_token()
    assert first != second
    assert len(first) >= 60
    assert hash_token(first) == hash_token(first)
    assert hash_token(first) != first
    assert len(hash_token(first)) == 64
