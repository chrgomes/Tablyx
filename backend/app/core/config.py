"""Application configuration, loaded from environment variables (prefix POS_)."""
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="POS_", env_file=".env", extra="ignore")

    environment: str = "development"  # development | test | production
    # Runtime connection: a NON-owner role so PostgreSQL row-level security applies.
    database_url: str = "postgresql+psycopg://pos_app:pos_app@localhost:5432/restaurant_pos"
    # Migration connection: the schema owner.
    migration_database_url: str = "postgresql+psycopg://pos_owner:pos_owner@localhost:5432/restaurant_pos"

    # Secrets. Development defaults only; production refuses to start with them (see validate_for_production).
    jwt_secret: str = Field(default="dev-only-jwt-secret-change-me-0123456789abcdef", min_length=32)
    pin_pepper: str = Field(default="dev-only-pin-pepper-change-me-0123456789abcdef", min_length=32)
    jwt_issuer: str = "restaurant-pos"

    access_token_minutes: int = 15
    pos_session_minutes: int = 12 * 60
    refresh_token_days: int = 14
    device_token_days: int = 365

    cookie_secure: bool = True
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = ["http://localhost:4200"]

    # Stripe (Phase 2). Test-mode keys (sk_test_...) in development. Card payments are switched
    # off, with a clear message, when no key is configured; nothing is simulated.
    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None  # Connect webhook endpoint signing secret (whsec_...)
    stripe_api_version: str | None = None  # pin in production; None = the SDK's version
    stripe_ca_bundle: str | None = None  # custom CA bundle (e.g. behind a TLS-inspecting proxy)
    public_app_url: str = "http://localhost:4200"  # for Connect onboarding return links
    # Public HTTPS base of the API, as cloud printers reach it. Defaults to public_app_url + api_prefix.
    public_api_url: str | None = None
    # Default platform fee for new merchant accounts (basis points + fixed cents per card payment).
    platform_fee_bps: int = 0
    platform_fee_fixed_cents: int = 0
    # How long a card payment may wait at the reader before it is cancelled.
    card_payment_timeout_seconds: int = 180

    login_max_failures: int = 5
    login_lockout_minutes: int = 15

    def validate_for_production(self) -> None:
        if self.environment == "production":
            if self.jwt_secret.startswith("dev-only") or self.pin_pepper.startswith("dev-only"):
                raise RuntimeError("POS_JWT_SECRET and POS_PIN_PEPPER must be set in production")
            if self.stripe_secret_key and self.stripe_secret_key.startswith("sk_test_"):
                raise RuntimeError("A Stripe test-mode key cannot be used in production")
            if self.stripe_secret_key and not self.stripe_webhook_secret:
                raise RuntimeError("POS_STRIPE_WEBHOOK_SECRET is required when Stripe is configured")
            if not self.cookie_secure:
                raise RuntimeError("POS_COOKIE_SECURE must be true in production")


    @property
    def public_api_base(self) -> str:
        return (self.public_api_url or self.public_app_url.rstrip("/") + self.api_prefix).rstrip("/")

    @property
    def stripe_test_mode(self) -> bool:
        return bool(self.stripe_secret_key) and not (self.stripe_secret_key or "").startswith(("sk_live_", "rk_live_"))


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.validate_for_production()
    return s
