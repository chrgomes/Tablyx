"""Online, mobile and QR-code ordering (Phase 4): the customer portal's settings per location,
customer accounts, promo codes, table QR sessions, assistance requests, deliveries and customer
notifications. Orders themselves stay in ``orders`` (one order engine for every channel)."""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, Boolean, DateTime, Index, Integer, LargeBinary, Numeric, String, Text, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import (
    AcceptMode, AssistanceKind, AssistanceStatus, DeliveryProviderCode, DeliveryStatus, DiscountType,
    NotificationChannel, NotificationStatus, QrOrderMode, TableSessionStatus,
)

# Monday = "0" … Sunday = "6"; each day a list of [open, close] in the location's local time.
DEFAULT_HOURS = {str(d): [["11:00", "21:00"]] for d in range(7)}


class Storefront(Timestamps, TenantScoped, Base):
    """A location's customer ordering portal (web, phone and QR) and how it takes orders."""

    __tablename__ = "storefronts"
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    # Public address: /order/<slug>. Unique across the platform (custom domains come with Phase 8).
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Branding
    display_name: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    brand_color: Mapped[str | None] = mapped_column(String(9))
    logo_url: Mapped[str | None] = mapped_column(String(500))
    hero_image_url: Mapped[str | None] = mapped_column(String(500))
    # Ordering
    pickup_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    delivery_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    accept_mode: Mapped[AcceptMode] = mapped_column(str_enum(AcceptMode), default=AcceptMode.AUTO)
    hours: Mapped[dict] = mapped_column(JSONB, default=lambda: dict(DEFAULT_HOURS))
    prep_minutes: Mapped[int] = mapped_column(Integer, default=20)
    slot_minutes: Mapped[int] = mapped_column(Integer, default=15)
    days_ahead: Mapped[int] = mapped_column(Integer, default=7)
    max_orders_per_slot: Mapped[int | None] = mapped_column(Integer)
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Payment
    pay_online: Mapped[bool] = mapped_column(Boolean, default=True)
    pay_in_store: Mapped[bool] = mapped_column(Boolean, default=True)
    tips_online: Mapped[bool] = mapped_column(Boolean, default=True)
    # Delivery
    delivery_provider: Mapped[DeliveryProviderCode] = mapped_column(
        str_enum(DeliveryProviderCode), default=DeliveryProviderCode.OWN)
    delivery_fee_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    delivery_min_subtotal_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    delivery_minutes: Mapped[int] = mapped_column(Integer, default=30)
    # Postal code areas (first three characters, e.g. "M5V") served; empty = any.
    delivery_postal_prefixes: Mapped[list[str]] = mapped_column(ARRAY(String(3)), default=list,
                                                                server_default=text("'{}'"))
    # QR-code table ordering
    qr_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    qr_order_mode: Mapped[QrOrderMode] = mapped_column(str_enum(QrOrderMode), default=QrOrderMode.SCAN)
    qr_auto_send: Mapped[bool] = mapped_column(Boolean, default=True)
    qr_pay_online: Mapped[bool] = mapped_column(Boolean, default=True)
    qr_assistance: Mapped[bool] = mapped_column(Boolean, default=True)
    qr_session_minutes: Mapped[int] = mapped_column(Integer, default=180)
    # Customer messages
    notify_email: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_sms: Mapped[bool] = mapped_column(Boolean, default=False)


class Customer(UUIDPk, Timestamps, TenantScoped, Base):
    """A customer of a restaurant company (shared by its locations): an online account (email + password), or a
    profile staff created at the POS or in the back office (no password; it becomes an account when the customer
    signs up online with the same email). Guests who check out without either are not stored here; their
    contact details stay on the order. CRM fields and visit statistics were added in Phase 6."""

    __tablename__ = "customers"
    __table_args__ = (UniqueConstraint("tenant_id", "email"), Index("ix_customers_tenant_phone", "tenant_id", "phone"))
    email: Mapped[str | None] = mapped_column(String(254))  # stored lower-case
    password_hash: Mapped[str | None] = mapped_column(String(200))  # None: no online account (yet)
    account_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # online sign-up
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str | None] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(20))  # E.164
    # Marketing consent (CASL): express consent, with when and how it was given.
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    marketing_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    marketing_consent_source: Mapped[str | None] = mapped_column(String(40))  # online_signup | pos | admin | …
    default_address: Mapped[dict | None] = mapped_column(JSONB)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    token_version: Mapped[int] = mapped_column(Integer, default=1)  # bump to sign out everywhere
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # CRM (Phase 6)
    source: Mapped[str] = mapped_column(String(20), default="online", server_default="online")  # online|pos|admin|catering
    birthday: Mapped[str | None] = mapped_column(String(5))  # "MM-DD" (no year)
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list, server_default=text("'{}'"))
    dietary_tags: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=list, server_default=text("'{}'"))
    preferences: Mapped[str | None] = mapped_column(String(500))  # seating, favourite dishes, allergies in words
    created_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                         index=False)
    # Visit statistics, kept current when an order with this customer is paid in full (and on a full refund).
    visit_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    total_spent_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    first_visit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_visit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PromoCode(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "promo_codes"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)
    code: Mapped[str] = mapped_column(String(40))  # upper-case
    description: Mapped[str | None] = mapped_column(String(200))
    discount_type: Mapped[DiscountType] = mapped_column(str_enum(DiscountType))
    value: Mapped[Decimal] = mapped_column(Numeric(12, 4))  # percent, or cents for an amount
    max_discount_cents: Mapped[int | None] = mapped_column(BigInteger)
    min_subtotal_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    max_redemptions: Mapped[int | None] = mapped_column(Integer)
    max_per_customer: Mapped[int | None] = mapped_column(Integer)
    location_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(PgUUID(as_uuid=True)), default=list,
                                                          server_default=text("'{}'"))  # empty = every location
    # Which customer orders may use it: "pickup", "delivery" (not QR table orders, which grow round by round).
    channels: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=lambda: ["pickup", "delivery"],
                                                server_default=text("'{pickup,delivery}'"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    redemption_count: Mapped[int] = mapped_column(Integer, default=0)


class PromoRedemption(UUIDPk, TenantScoped, Base):
    __tablename__ = "promo_redemptions"
    __table_args__ = (UniqueConstraint("order_id"),)
    promo_code_id: Mapped[uuid.UUID] = fk("promo_codes.id", ondelete="CASCADE")
    order_id: Mapped[uuid.UUID] = fk("orders.id", ondelete="CASCADE")
    customer_id: Mapped[uuid.UUID | None] = fk("customers.id", nullable=True, ondelete="SET NULL")
    email: Mapped[str | None] = mapped_column(String(254))
    discount_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # order cancelled/rejected
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TableSession(UUIDPk, Timestamps, TenantScoped, Base):
    """Guests ordering from a table's QR code. Orders are only taken while the session is open: it
    closes when the table's bill is closed, when staff close it, or after a period without activity."""

    __tablename__ = "table_sessions"
    __table_args__ = (Index("uq_table_sessions_open_table", "table_id", unique=True,
                            postgresql_where=text("status = 'open'")),)
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    table_id: Mapped[uuid.UUID] = fk("dining_tables.id", ondelete="CASCADE")
    status: Mapped[TableSessionStatus] = mapped_column(str_enum(TableSessionStatus), default=TableSessionStatus.OPEN)
    order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True, ondelete="SET NULL")
    opened_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_reason: Mapped[str | None] = mapped_column(String(40))
    round_ids: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list, server_default=text("'{}'"))


class AssistanceRequest(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "assistance_requests"
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    table_id: Mapped[uuid.UUID] = fk("dining_tables.id", ondelete="CASCADE")
    session_id: Mapped[uuid.UUID | None] = fk("table_sessions.id", nullable=True, ondelete="SET NULL")
    kind: Mapped[AssistanceKind] = mapped_column(str_enum(AssistanceKind))
    note: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[AssistanceStatus] = mapped_column(str_enum(AssistanceStatus), default=AssistanceStatus.OPEN,
                                                     index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")


class DeliveryIntegration(UUIDPk, Timestamps, TenantScoped, Base):
    """A location's own account with a courier service. Credentials are encrypted at rest with the
    server's data key (POS_DATA_ENCRYPTION_KEY) and never returned by the API."""

    __tablename__ = "delivery_integrations"
    __table_args__ = (UniqueConstraint("location_id", "provider"),)
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    provider: Mapped[DeliveryProviderCode] = mapped_column(str_enum(DeliveryProviderCode))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    credentials_enc: Mapped[str] = mapped_column(Text)
    credential_hint: Mapped[str | None] = mapped_column(String(80))  # e.g. "client …a1b2", for the settings page
    sandbox: Mapped[bool] = mapped_column(Boolean, default=True)
    pickup_instructions: Mapped[str | None] = mapped_column(String(300))
    last_error: Mapped[str | None] = mapped_column(String(300))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Delivery(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "deliveries"
    __table_args__ = (UniqueConstraint("order_id"), Index("ix_deliveries_provider_ref", "provider", "provider_ref"))
    order_id: Mapped[uuid.UUID] = fk("orders.id", ondelete="CASCADE")
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    provider: Mapped[DeliveryProviderCode] = mapped_column(str_enum(DeliveryProviderCode))
    integration_id: Mapped[uuid.UUID | None] = fk("delivery_integrations.id", nullable=True, ondelete="SET NULL")
    status: Mapped[DeliveryStatus] = mapped_column(str_enum(DeliveryStatus), default=DeliveryStatus.PENDING,
                                                   index=True)
    external_id: Mapped[str] = mapped_column(String(80))  # our id, sent to the provider
    provider_ref: Mapped[str | None] = mapped_column(String(100))
    provider_status: Mapped[str | None] = mapped_column(String(40))
    fee_cents: Mapped[int | None] = mapped_column(BigInteger)  # what the courier service charges the restaurant
    tracking_url: Mapped[str | None] = mapped_column(String(500))
    courier_name: Mapped[str | None] = mapped_column(String(80))
    courier_phone: Mapped[str | None] = mapped_column(String(40))
    pickup_eta: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dropoff_eta: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    picked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[str | None] = mapped_column(String(300))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Notification(UUIDPk, Timestamps, TenantScoped, Base):
    """Outbox of customer messages (email / SMS). Sent by the background worker; a message is only
    'sent' when the provider accepted it."""

    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_status_send_after", "status", "send_after"),)
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True, ondelete="CASCADE")
    channel: Mapped[NotificationChannel] = mapped_column(str_enum(NotificationChannel))
    kind: Mapped[str] = mapped_column(String(40))  # confirmed, ready, out_for_delivery, delivered, rejected...
    to_address: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str | None] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[NotificationStatus] = mapped_column(str_enum(NotificationStatus), default=NotificationStatus.QUEUED)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    send_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    provider_ref: Mapped[str | None] = mapped_column(String(100))
    error: Mapped[str | None] = mapped_column(String(300))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Phase 7c: a report file sent with an email (scheduled reports)
    attachment: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    attachment_name: Mapped[str | None] = mapped_column(String(120))
    attachment_type: Mapped[str | None] = mapped_column(String(100))
