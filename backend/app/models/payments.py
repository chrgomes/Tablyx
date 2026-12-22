"""Payments (Phase 2). No card data is stored: card numbers, CVV and PINs never reach this
system. Only provider references and the non-sensitive details Stripe returns for receipts
(brand, last four digits, entry mode, EMV application name/id, authorization code)."""
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import MerchantStatus, PaymentMethod, PaymentState, ReaderStatus, RefundState


class MerchantAccount(UUIDPk, Timestamps, TenantScoped, Base):
    """A restaurant's own payment account (Stripe Connect connected account, direct charges:
    the restaurant is the merchant of record and funds settle to it directly)."""

    __tablename__ = "merchant_accounts"
    __table_args__ = (UniqueConstraint("restaurant_id"), UniqueConstraint("provider", "provider_account_id"))
    restaurant_id: Mapped[uuid.UUID] = fk("restaurants.id", ondelete="RESTRICT")
    provider: Mapped[str] = mapped_column(String(20), default="stripe")
    provider_account_id: Mapped[str] = mapped_column(String(64))
    livemode: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[MerchantStatus] = mapped_column(str_enum(MerchantStatus), default=MerchantStatus.ONBOARDING)
    charges_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    payouts_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    details_submitted: Mapped[bool] = mapped_column(Boolean, default=False)
    requirements_due: Mapped[list[str]] = mapped_column(ARRAY(String(120)), default=list, server_default=text("'{}'"))
    disabled_reason: Mapped[str | None] = mapped_column(String(120))
    country: Mapped[str] = mapped_column(String(2), default="CA")
    default_currency: Mapped[str] = mapped_column(String(3), default="cad")
    # Platform fee per card payment. Set by the platform (Phase 8 super-admin), never by the tenant.
    platform_fee_bps: Mapped[int] = mapped_column(Integer, default=0)
    platform_fee_fixed_cents: Mapped[int] = mapped_column(Integer, default=0)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LocationPaymentSettings(Timestamps, TenantScoped, Base):
    __tablename__ = "location_payment_settings"
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    cash_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    card_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    tips_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    tip_percentages: Mapped[list[int]] = mapped_column(ARRAY(Integer), default=lambda: [15, 18, 20],
                                                        server_default=text("'{15,18,20}'"))
    tip_custom_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    receipt_header: Mapped[str | None] = mapped_column(String(300))
    receipt_footer: Mapped[str | None] = mapped_column(String(300))
    # Stripe Terminal Location (tml_...) on the restaurant's connected account.
    provider_location_id: Mapped[str | None] = mapped_column(String(64))


class TerminalReader(UUIDPk, Timestamps, TenantScoped, Base):
    """A certified card reader registered to a location (Stripe Terminal smart reader)."""

    __tablename__ = "terminal_readers"
    __table_args__ = (UniqueConstraint("provider", "provider_reader_id"),)
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    merchant_account_id: Mapped[uuid.UUID] = fk("merchant_accounts.id", ondelete="RESTRICT")
    provider: Mapped[str] = mapped_column(String(20), default="stripe")
    provider_reader_id: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(100))
    device_type: Mapped[str | None] = mapped_column(String(40))
    serial_number: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[ReaderStatus] = mapped_column(str_enum(ReaderStatus), default=ReaderStatus.UNKNOWN)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Payment(UUIDPk, Timestamps, TenantScoped, Base):
    """One payment attempt against an order. A declined or cancelled card attempt stays on
    record; retrying creates a new payment. Every state change is logged in payment_events."""

    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key"),
        UniqueConstraint("provider", "provider_ref"),
        CheckConstraint("amount_cents > 0", name="amount_pos"),
        CheckConstraint("tip_cents >= 0", name="tip_nonneg"),
        CheckConstraint("rounding_cents BETWEEN -2 AND 2", name="rounding_bounds"),
        CheckConstraint("refunded_cents >= 0 AND refunded_cents <= amount_cents + tip_cents", name="refund_bounds"),
        Index("ix_payments_location_created", "location_id", "created_at"),
    )
    order_id: Mapped[uuid.UUID] = fk("orders.id", ondelete="RESTRICT")
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="RESTRICT")
    method: Mapped[PaymentMethod] = mapped_column(str_enum(PaymentMethod))
    state: Mapped[PaymentState] = mapped_column(str_enum(PaymentState), default=PaymentState.PENDING, index=True)
    currency: Mapped[str] = mapped_column(String(3), default="cad")
    amount_cents: Mapped[int] = mapped_column(BigInteger)  # applied to the bill
    tip_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    refunded_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # of amount + tip
    tendered_cents: Mapped[int | None] = mapped_column(BigInteger)  # cash
    change_cents: Mapped[int | None] = mapped_column(BigInteger)  # cash
    # Cash only: Canada has no pennies, so the cash total is rounded to the nearest 5 cents. The bill is settled
    # with amount_cents; the drawer receives charged_cents + rounding_cents.
    rounding_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    idempotency_key: Mapped[str] = mapped_column(String(80))
    split_label: Mapped[str | None] = mapped_column(String(60))  # e.g. "1 of 3", "Seat 2"

    provider: Mapped[str | None] = mapped_column(String(20))
    provider_ref: Mapped[str | None] = mapped_column(String(64))  # PaymentIntent id
    merchant_account_id: Mapped[uuid.UUID | None] = fk("merchant_accounts.id", nullable=True, ondelete="RESTRICT")
    reader_id: Mapped[uuid.UUID | None] = fk("terminal_readers.id", nullable=True, ondelete="SET NULL")
    livemode: Mapped[bool | None] = mapped_column(Boolean)
    application_fee_cents: Mapped[int | None] = mapped_column(BigInteger)
    failure_code: Mapped[str | None] = mapped_column(String(80))
    failure_message: Mapped[str | None] = mapped_column(String(300))
    # Non-sensitive card details for receipts and lookups (never the card number).
    card_brand: Mapped[str | None] = mapped_column(String(30))
    card_last4: Mapped[str | None] = mapped_column(String(4))  # a gift card: its last 4
    gift_card_id: Mapped[uuid.UUID | None] = fk("gift_cards.id", nullable=True, ondelete="RESTRICT", index=False)
    card_funding: Mapped[str | None] = mapped_column(String(20))
    card_network: Mapped[str | None] = mapped_column(String(30))  # e.g. interac
    wallet: Mapped[str | None] = mapped_column(String(30))
    entry_mode: Mapped[str | None] = mapped_column(String(40))
    receipt: Mapped[dict | None] = mapped_column(JSONB)  # EMV receipt fields from the provider

    employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    device_id: Mapped[uuid.UUID | None] = fk("devices.id", nullable=True, ondelete="SET NULL")
    succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    refunds: Mapped[list["Refund"]] = relationship(back_populates="payment", lazy="selectin",
                                                   order_by="Refund.created_at")

    @property
    def charged_cents(self) -> int:
        return self.amount_cents + self.tip_cents

    @property
    def cash_cents(self) -> int | None:
        """Cash actually taken (after rounding); None for other methods."""
        return self.charged_cents + self.rounding_cents if self.method == PaymentMethod.CASH else None


class Refund(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "refunds"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key"),
        CheckConstraint("amount_cents > 0", name="amount_pos"),
        CheckConstraint("rounding_cents BETWEEN -2 AND 2", name="rounding_bounds"),
    )
    payment_id: Mapped[uuid.UUID] = fk("payments.id", ondelete="RESTRICT")
    order_id: Mapped[uuid.UUID] = fk("orders.id", ondelete="RESTRICT")
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[RefundState] = mapped_column(str_enum(RefundState), default=RefundState.PENDING)
    reason: Mapped[str] = mapped_column(String(200))
    rounding_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # cash handed back
    idempotency_key: Mapped[str] = mapped_column(String(80))
    provider_ref: Mapped[str | None] = mapped_column(String(64))  # re_... (or reader action)
    reader_id: Mapped[uuid.UUID | None] = fk("terminal_readers.id", nullable=True, ondelete="SET NULL")
    failure_code: Mapped[str | None] = mapped_column(String(80))
    failure_message: Mapped[str | None] = mapped_column(String(300))
    employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    approved_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    payment: Mapped[Payment] = relationship(back_populates="refunds")


class PaymentEvent(UUIDPk, TenantScoped, Base):
    """Immutable transaction history: the runtime role may only INSERT and SELECT."""

    __tablename__ = "payment_events"
    __table_args__ = (Index("ix_payment_events_payment_created", "payment_id", "created_at"),)
    payment_id: Mapped[uuid.UUID] = fk("payments.id", ondelete="RESTRICT", index=False)
    refund_id: Mapped[uuid.UUID | None] = fk("refunds.id", nullable=True, ondelete="RESTRICT")
    kind: Mapped[str] = mapped_column(String(60))  # payment.created, payment.succeeded, refund.succeeded, ...
    state_from: Mapped[str | None] = mapped_column(String(32))
    state_to: Mapped[str | None] = mapped_column(String(32))
    amount_cents: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(20))  # staff | provider | webhook | reconcile
    provider_event_id: Mapped[str | None] = mapped_column(String(80))
    employee_id: Mapped[uuid.UUID | None] = mapped_column()
    data: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WebhookEvent(Base):
    """Platform-level record of received provider webhooks, for de-duplication and replay.
    Holds only ids and types, never payloads."""

    __tablename__ = "webhook_events"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)  # provider event id (evt_...)
    provider: Mapped[str] = mapped_column(String(20))
    type: Mapped[str] = mapped_column(String(80))
    account: Mapped[str | None] = mapped_column(String(64))
    livemode: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="received")  # received | processed | ignored | failed
    error: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
