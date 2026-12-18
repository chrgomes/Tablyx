"""Which payment provider the app uses. Card payments are unavailable (with a clear error)
when no provider is configured; there is no stand-in implementation."""
from functools import lru_cache

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.payments.provider import PaymentProvider

_override: PaymentProvider | None = None


@lru_cache
def _stripe() -> PaymentProvider | None:
    s = get_settings()
    if not s.stripe_secret_key:
        return None
    from app.modules.payments.stripe_provider import StripeProvider

    return StripeProvider(s.stripe_secret_key, s.stripe_webhook_secret, api_version=s.stripe_api_version,
                          ca_bundle=s.stripe_ca_bundle)


def get_provider() -> PaymentProvider | None:
    return _override if _override is not None else _stripe()


def require_provider() -> PaymentProvider:
    p = get_provider()
    if p is None:
        raise AppError("Card payments are not configured on this server", code="card_payments_unavailable")
    return p


def set_provider(provider: PaymentProvider | None) -> None:
    """Install a provider explicitly (used by automated tests to drive the payment service)."""
    global _override
    _override = provider
