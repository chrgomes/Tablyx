"""Trials and billing (Phase 8b): one subscription row per tenant (its billing state), Tablyx's own invoices to the
tenant, and the Stripe Billing webhook events applied to them.

``tenant_subscriptions`` and ``subscription_invoices`` are tenant data with row-level security, like the 8a
overrides: the platform portal binds one tenant before reading or changing them, and cross-tenant lists go through
narrow SECURITY DEFINER functions. ``billing_events`` is platform data (event ids and types only, never payloads).

The plan itself stays in ``tenants.plan_code``.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPk


class TenantSubscription(UUIDPk, Timestamps, TenantScoped, Base):
    """A tenant's billing state. ``state`` is what was last recorded; the effective state (trial over, grace over,
    paid period over) is worked out from the dates on every request, so access never waits for the background job."""

    __tablename__ = "tenant_subscriptions"
    __table_args__ = (UniqueConstraint("tenant_id"),)
    state: Mapped[str] = mapped_column(String(20), default="trialing")  # trialing | active | past_due | read_only
    read_only_reason: Mapped[str | None] = mapped_column(String(30))
    state_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    grace_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # past due: read-only after this
    paid_through: Mapped[date | None] = mapped_column(Date)  # manual billing: the last day paid for
    billing_province: Mapped[str | None] = mapped_column(String(2))  # GST/HST place of supply; default first location
    # Stripe Billing (test mode until the Stripe hold lifts)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    stripe_status: Mapped[str | None] = mapped_column(String(30))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    last_stripe_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminders_sent: Mapped[list[str]] = mapped_column(JSONB, default=list)  # e.g. trial-4, trial-1, read_only


class SubscriptionInvoice(UUIDPk, Timestamps, TenantScoped, Base):
    """An invoice from Tablyx to the tenant: made by platform staff (paid by e-transfer or cheque) or copied from
    Stripe Billing. Amounts are integer cents; tax lines are GST/HST with their rates."""

    __tablename__ = "subscription_invoices"
    number: Mapped[str] = mapped_column(String(20), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | paid | void | uncollectible
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    plan_code: Mapped[str | None] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(300))
    subtotal_cents: Mapped[int] = mapped_column(Integer)
    tax_lines: Mapped[list[dict]] = mapped_column(JSONB, default=list)  # [{name, rate_bps, amount_cents}]
    tax_cents: Mapped[int] = mapped_column(Integer, default=0)
    total_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="CAD")
    province: Mapped[str | None] = mapped_column(String(2))
    due_on: Mapped[date | None] = mapped_column(Date)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_via: Mapped[str | None] = mapped_column(String(10))  # stripe | manual
    payment_method: Mapped[str | None] = mapped_column(String(20))  # card | etransfer | cheque | other
    reference: Mapped[str | None] = mapped_column(String(120))
    void_reason: Mapped[str | None] = mapped_column(String(500))
    created_by_name: Mapped[str | None] = mapped_column(String(120))
    stripe_invoice_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    hosted_url: Mapped[str | None] = mapped_column(String(500))
    pdf_url: Mapped[str | None] = mapped_column(String(500))


class BillingEvent(Base):
    """A Stripe Billing webhook event, recorded once (de-duplication and a trail). Ids and types only."""

    __tablename__ = "billing_events"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)  # evt_...
    type: Mapped[str] = mapped_column(String(80))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), index=True)
    livemode: Mapped[bool] = mapped_column(Boolean, default=False)
    event_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="received")  # received | processed | ignored | failed
    error: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
