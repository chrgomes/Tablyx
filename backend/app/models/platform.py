"""SaaS platform administration (Phase 8): plans, platform staff, their audit log, and per-tenant overrides and notes.

Platform tables (plans, platform_users, platform_audit_log) have no tenant_id: they belong to Tablyx, not to a
restaurant. Per-tenant tables (tenant_overrides, tenant_notes) are tenant-scoped and protected by row-level security
like every other tenant table; the platform API binds its session to one tenant before reading or changing them.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Index, Integer, String, Text, func, text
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
