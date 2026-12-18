"""Encryption of secrets stored in the database (integration credentials). Symmetric (Fernet:
AES-128-CBC + HMAC-SHA256) with the server key POS_DATA_ENCRYPTION_KEY, which lives outside the
database. Without the key, secrets cannot be saved."""
import json
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings
from app.core.errors import AppError


@lru_cache
def _fernet() -> Fernet | None:
    key = get_settings().data_encryption_key
    return Fernet(key.encode()) if key else None


def available() -> bool:
    return _fernet() is not None


def encrypt_json(data: dict) -> str:
    f = _fernet()
    if f is None:
        raise AppError("This server has no data encryption key (POS_DATA_ENCRYPTION_KEY), so credentials cannot "
                       "be stored", code="encryption_unavailable")
    return f.encrypt(json.dumps(data).encode()).decode()


def decrypt_json(token: str) -> dict:
    f = _fernet()
    if f is None:
        raise AppError("This server has no data encryption key", code="encryption_unavailable")
    try:
        return json.loads(f.decrypt(token.encode()))
    except InvalidToken:
        raise AppError("Stored credentials cannot be read with this server's key; enter them again",
                       code="credentials_unreadable") from None
