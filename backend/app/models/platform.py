"""SaaS platform administration (Phase 8): plans, platform staff, their audit log, and per-tenant overrides and notes.

Platform tables (plans, platform_users, platform_audit_log) have no tenant_id: they belong to Tablyx, not to a
restaurant. Per-tenant tables (tenant_overrides, tenant_notes) are tenant-scoped and protected by row-level security
like every other tenant table; the platform API binds its session to one tenant before reading or changing them.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPk, fk


class Plan(Timestamps, Base):
    """A subscription tier. Limits left empty mean unlimited."""

    __tablename__ = "plans"
    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(300))
    price_cents: Mapped[int] = mapped_column(Integer, default=0)  # per month, CAD, before GST/HST
    extra_location_price_cents: Mapped[int] = mapped_column(Integer, default=0)
    included_locations: Mapped[int | None] = mapped_column(Integer)  # locations covered by price_cents
    max_locations: Mapped[int | None] = mapped_column(Integer)
    max_devices: Mapped[int | None] = mapped_column(Integer)
    devices_per_location: Mapped[int | None] = mapped_column(Integer)  # used when max_devices is empty
    max_staff: Mapped[int | None] = mapped_column(Integer)
    features: Mapped[list[str]] = mapped_column(JSONB, default=list)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)  # retired plans keep their tenants
    # Stripe Billing (8b): the plan's product and monthly prices, made by "Sync to Stripe"
    stripe_product_id: Mapped[str | None] = mapped_column(String(64))
    stripe_price_id: Mapped[str | None] = mapped_column(String(64))
    stripe_extra_location_price_id: Mapped[str | None] = mapped_column(String(64))


class PlatformUser(UUIDPk, Timestamps, Base):
    """Tablyx staff. Separate from restaurant employees; sign-in needs an authenticator-app code."""

    __tablename__ = "platform_users"
    __table_args__ = (Index("uq_platform_users_email_lower", func.lower(text("email")), unique=True),)
    email: Mapped[str] = mapped_column(String(254))
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20))  # owner | support | billing
    password_hash: Mapped[str] = mapped_column(String(255))
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)  # encrypted with the server data key
    totp_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    totp_last_step: Mapped[int | None] = mapped_column(Integer)  # a code is accepted once
    recovery_codes: Mapped[list[str]] = mapped_column(JSONB, default=list)  # sha256 hashes, removed when used
    session_epoch: Mapped[int] = mapped_column(Integer, default=0)  # bumped to sign out everywhere
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class PlatformAuditLog(UUIDPk, Base):
    """Append-only: the runtime role may insert and read, never update or delete."""

    __tablename__ = "platform_audit_log"
    __table_args__ = (Index("ix_platform_audit_log_tenant_created", "tenant_id", "created_at"),)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(index=True)  # platform user; empty for the command line
    actor_name: Mapped[str | None] = mapped_column(String(120))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column()  # no foreign key: the log outlives tenants
    action: Mapped[str] = mapped_column(String(80), index=True)
    reason: Mapped[str | None] = mapped_column(String(500))
    data: Mapped[dict | None] = mapped_column(JSONB)
    ip_address: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class TenantOverride(UUIDPk, Timestamps, TenantScoped, Base):
    """An exception to the plan for one tenant: extra locations, devices or staff, or one extra feature."""

    __tablename__ = "tenant_overrides"
    kind: Mapped[str] = mapped_column(String(20))  # locations | devices | staff | feature
    amount: Mapped[int | None] = mapped_column(Integer)
    feature: Mapped[str | None] = mapped_column(String(40))
    ends_on: Mapped[date | None] = mapped_column(Date)  # last day it applies; empty = until ended
    reason: Mapped[str] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = fk("platform_users.id", nullable=True, ondelete="SET NULL")
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TenantNote(UUIDPk, TenantScoped, Base):
    __tablename__ = "tenant_notes"
    body: Mapped[str] = mapped_column(Text)
    author_id: Mapped[uuid.UUID | None] = fk("platform_users.id", nullable=True, ondelete="SET NULL")
    author_name: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BetaInvite(UUIDPk, Timestamps, Base):
    """A single-use invite link to sign up as a beta tester (Phase 8a.1). Only a hash of the token is stored; the link
    is shown once, when it is made. Platform table: no tenant_id until it is used."""

    __tablename__ = "beta_invites"
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str | None] = mapped_column(String(254))  # when set, only this address can use it
    note: Mapped[str | None] = mapped_column(String(300))
    plan_code: Mapped[str] = mapped_column(String(40), ForeignKey("plans.code"))
    free_until: Mapped[date] = mapped_column(Date)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = fk("platform_users.id", nullable=True, ondelete="SET NULL")
    created_by_name: Mapped[str | None] = mapped_column(String(120))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_tenant_id: Mapped[uuid.UUID | None] = fk("tenants.id", nullable=True, ondelete="SET NULL")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(500))


class TenantFeedback(UUIDPk, TenantScoped, Base):
    """A message sent from the restaurant's own apps with the feedback button (Phase 8a.1)."""

    __tablename__ = "tenant_feedback"
    employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    author_name: Mapped[str | None] = mapped_column(String(200))
    page: Mapped[str | None] = mapped_column(String(300))  # where in the app it was sent from
    app: Mapped[str] = mapped_column(String(10))  # admin | pos
    message: Mapped[str] = mapped_column(Text)
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handled_by_name: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TenantUsageDaily(Base):
    """Nightly usage counts per tenant (Phase 8c). Platform data, no row-level security: it holds counts only, never
    the restaurant's records. Filled by platform_snapshot_usage(day)."""

    __tablename__ = "tenant_usage_daily"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True,
                                                 index=True)
    locations: Mapped[int] = mapped_column(Integer, default=0)
    devices: Mapped[int] = mapped_column(Integer, default=0)
    staff: Mapped[int] = mapped_column(Integer, default=0)
    orders_day: Mapped[int] = mapped_column(Integer, default=0)
    sales_day_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    orders_30d: Mapped[int] = mapped_column(Integer, default=0)
    sales_30d_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    last_order_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sign_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupportGrant(UUIDPk, Timestamps, TenantScoped, Base):
    """The restaurant's permission for Tablyx support to look at its data, read-only, until a set time (Phase 8c)."""

    __tablename__ = "support_grants"
    granted_by: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    granted_by_name: Mapped[str | None] = mapped_column(String(200))
    hours: Mapped[int] = mapped_column(Integer)
    until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(500))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_by_name: Mapped[str | None] = mapped_column(String(200))
