"""Password/PIN hashing, token creation and verification."""
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import get_settings

_hasher = PasswordHasher()
# Used to equalise timing when an account does not exist.
_DUMMY_HASH = _hasher.hash("timing-equaliser")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def pin_lookup_key(tenant_id: UUID, pin: str) -> str:
    """Keyed HMAC of a PIN, scoped to the tenant.

    PINs are short, so a plain hash would be trivially reversible. The server-side pepper
    (never stored in the database) makes a leaked table useless on its own, and the HMAC is
    deterministic so a PIN can be located with an indexed lookup instead of hashing against
    every employee. PIN attempts are rate-limited and locked out per device.
    """
    key = get_settings().pin_pepper.encode()
    return hmac.new(key, f"{tenant_id}:{pin}".encode(), hashlib.sha256).hexdigest()


def new_opaque_token() -> str:
    return secrets.token_urlsafe(48)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def create_jwt(claims: dict[str, Any], minutes: int, token_type: str) -> tuple[str, datetime]:
    s = get_settings()
    exp = _now() + timedelta(minutes=minutes)
    payload = {
        "jti": secrets.token_hex(8),  # callers may supply their own jti (device tokens do)
        **{k: str(v) if isinstance(v, UUID) else v for k, v in claims.items()},
        "typ": token_type,
        "iss": s.jwt_issuer,
        "iat": int(_now().timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256"), exp


def decode_jwt(token: str, token_type: str) -> dict[str, Any]:
    s = get_settings()
    payload = jwt.decode(
        token, s.jwt_secret, algorithms=["HS256"], issuer=s.jwt_issuer,
        options={"require": ["exp", "iat", "iss", "typ"]},
    )
    if payload.get("typ") != token_type:
        raise jwt.InvalidTokenError("wrong token type")
    return payload
