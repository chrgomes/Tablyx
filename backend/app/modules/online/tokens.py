"""Customer-facing links. A tracking token is derived from the order id with a server key, so it can be
re-created for later messages without storing it; the database keeps only its SHA-256 for lookups."""
import base64
import hashlib
import hmac
import uuid

from app.core.config import get_settings
from app.core.security import sha256_hex


def tracking_token(order_id: uuid.UUID) -> str:
    key = get_settings().jwt_secret.encode()
    digest = hmac.new(key, b"order-track:" + order_id.bytes, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest[:24]).decode().rstrip("=")


def tracking_hash(token: str) -> str:
    return sha256_hex(token)


def tracking_url(slug: str, order_id: uuid.UUID) -> str:
    return f"{get_settings().public_app_url.rstrip('/')}/order/{slug}/track/{tracking_token(order_id)}"


def store_url(slug: str) -> str:
    return f"{get_settings().public_app_url.rstrip('/')}/order/{slug}"


def table_url(qr_token: str) -> str:
    return f"{get_settings().public_app_url.rstrip('/')}/t/{qr_token}"
