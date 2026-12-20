"""Application configuration, loaded from environment variables (prefix POS_)."""
from functools import lru_cache
from typing import Literal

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
    # Stripe Billing (8b): signing secret of the Tablyx subscriptions webhook endpoint (/billing/stripe/webhook)
    stripe_billing_webhook_secret: str | None = None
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

    # Stripe publishable key (pk_test_... / pk_live_...) for card payments in the customer portal.
    stripe_publishable_key: str | None = None
    # How long an online order waits for its card payment before it is cancelled.
    online_payment_minutes: int = 30

    # Encrypts integration credentials stored in the database (courier services). A Fernet key:
    # python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    data_encryption_key: str | None = None

    # Customer messages (Phase 4). Each channel is off until configured; nothing is simulated.
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_from_number: str | None = None  # E.164, or use a messaging service
    twilio_messaging_service_sid: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_starttls: bool = True
    smtp_from: str | None = None  # e.g. "Orders <orders@example.com>"

    # Background worker (scheduled orders, payment expiry, messages, courier follow-up).
    jobs_enabled: bool = True
    jobs_interval_seconds: int = 15

    # SaaS administration (Phase 8). New sign-ups start on this plan; platform staff sessions end after this many
    # idle minutes.
    signup_plan: str = "growth"
    # "invite": sign-up needs a beta invite link (8a.1); "open": anyone can sign up (a trial on signup_plan)
    signup_mode: Literal["invite", "open"] = "invite"
    platform_session_minutes: int = 30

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
            if self.stripe_publishable_key and self.stripe_publishable_key.startswith("pk_test_"):
                raise RuntimeError("A Stripe test-mode publishable key cannot be used in production")
            if not self.cookie_secure:
                raise RuntimeError("POS_COOKIE_SECURE must be true in production")


    @property
    def sms_configured(self) -> bool:
        return bool(self.twilio_account_sid and self.twilio_auth_token
                    and (self.twilio_from_number or self.twilio_messaging_service_sid))

    @property
    def email_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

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
