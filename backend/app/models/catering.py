"""Catering management (Phase 5): settings per location, catering packages, and catering events.

A catering event is the commercial wrapper (event details, quote, deposit, deadlines, cancellation policy) around
an ordinary order (``channel = catering``): its lines, prices, taxes, payments, kitchen tickets and receipts all
go through the central order engine like every other channel."""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import CateringPricing, CateringStatus

# Tiers from the most notice to the least. ``min_hours``: notice before the event (at least this many hours);
# ``keep``: what the restaurant keeps on cancellation: "none", "deposit", "all", or "percent" (of the total).
DEFAULT_CANCELLATION_POLICY = [
    {"min_hours": 168, "keep": "none"},
    {"min_hours": 72, "keep": "deposit"},
    {"min_hours": 0, "keep": "all"},
]
DIETARY_TAGS = ("vegetarian", "vegan", "gluten_free", "dairy_free", "nut_free", "halal", "kosher")


class CateringSettings(Timestamps, TenantScoped, Base):
    """How a location takes catering orders."""

    __tablename__ = "catering_settings"
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    accept_requests: Mapped[bool] = mapped_column(Boolean, default=True)  # request form on the ordering page
    min_notice_hours: Mapped[int] = mapped_column(Integer, default=48)  # for customer requests
    max_days_ahead: Mapped[int] = mapped_column(Integer, default=180)
    min_guests: Mapped[int] = mapped_column(Integer, default=10)
    deposit_percent: Mapped[int] = mapped_column(Integer, default=25)
    balance_due_days: Mapped[int] = mapped_column(Integer, default=3)  # days before the event
    quote_valid_days: Mapped[int] = mapped_column(Integer, default=7)
    production_lead_minutes: Mapped[int] = mapped_column(Integer, default=180)  # kitchen start before ready time
    delivery_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    delivery_fee_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    delivery_minutes: Mapped[int] = mapped_column(Integer, default=30)  # travel: ready this long before arrival
    cancellation_policy: Mapped[list] = mapped_column(JSONB, default=lambda: [dict(t) for t in DEFAULT_CANCELLATION_POLICY])
    terms: Mapped[str | None] = mapped_column(Text)  # shown on quotes and invoices
    notify_email: Mapped[str | None] = mapped_column(String(254))  # the restaurant's catering inbox (new requests)


class CateringPackage(UUIDPk, Timestamps, TenantScoped, Base):
    """A priced catering offer (e.g. "Lunch box", "Taco bar for 20") made of menu products."""

    __tablename__ = "catering_packages"
    restaurant_id: Mapped[uuid.UUID] = fk("restaurants.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    pricing: Mapped[CateringPricing] = mapped_column(str_enum(CateringPricing), default=CateringPricing.PER_PERSON)
    price_cents: Mapped[int] = mapped_column(BigInteger)  # per person, or per package
    serves: Mapped[int | None] = mapped_column(Integer)  # people one package serves (per-package pricing)
    min_quantity: Mapped[int] = mapped_column(Integer, default=1)
    tax_category_id: Mapped[uuid.UUID] = fk("tax_categories.id", ondelete="RESTRICT")
    dietary_tags: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=list)
    image_url: Mapped[str | None] = mapped_column(String(500))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    items: Mapped[list["CateringPackageItem"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="CateringPackageItem.position")


class CateringPackageItem(UUIDPk, TenantScoped, Base):
    """What the kitchen makes for one unit (one person, or one package)."""

    __tablename__ = "catering_package_items"
    package_id: Mapped[uuid.UUID] = fk("catering_packages.id", ondelete="CASCADE")
    product_id: Mapped[uuid.UUID | None] = fk("products.id", nullable=True, ondelete="SET NULL")
    name: Mapped[str] = mapped_column(String(160))
    quantity: Mapped[Decimal] = mapped_column(Numeric(8, 3))  # per unit; may be fractional (0.5 tray per person)
    position: Mapped[int] = mapped_column(Integer, default=0)


class CateringEvent(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "catering_events"
    __table_args__ = (
        UniqueConstraint("order_id"),
        UniqueConstraint("token_hash"),
        Index("ix_catering_events_location_serve_at", "location_id", "serve_at"),
        Index("ix_catering_events_status", "status"),
    )
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="RESTRICT")
    order_id: Mapped[uuid.UUID] = fk("orders.id", ondelete="RESTRICT")
    status: Mapped[CateringStatus] = mapped_column(str_enum(CateringStatus), default=CateringStatus.DRAFT)
    source: Mapped[str] = mapped_column(String(10), default="staff")  # staff | online
    customer_id: Mapped[uuid.UUID | None] = fk("customers.id", nullable=True, ondelete="SET NULL")
    # event
    event_name: Mapped[str | None] = mapped_column(String(160))
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # when the event starts
    serve_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # pickup time, or delivery arrival
    guest_count: Mapped[int] = mapped_column(Integer)
    contact_name: Mapped[str] = mapped_column(String(120))
    contact_email: Mapped[str | None] = mapped_column(String(254))
    contact_phone: Mapped[str | None] = mapped_column(String(40))
    company: Mapped[str | None] = mapped_column(String(160))
    event_instructions: Mapped[str | None] = mapped_column(Text)  # set-up, access, on-site contact...
    dietary_counts: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"vegetarian": 6, "gluten_free": 2}
    dietary_notes: Mapped[str | None] = mapped_column(Text)  # allergies and anything else
    internal_notes: Mapped[str | None] = mapped_column(Text)  # staff only
    # quote and money
    deposit_percent: Mapped[int] = mapped_column(Integer, default=25)
    deposit_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # fixed when the quote is accepted
    balance_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    token_hash: Mapped[str] = mapped_column(String(64))  # the customer's private link (/catering/<token>)
    quote_version: Mapped[int] = mapped_column(Integer, default=0)
    quote_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quote_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by: Mapped[str | None] = mapped_column(String(120))  # name typed by the customer, or "staff: <name>"
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    policy: Mapped[list | None] = mapped_column(JSONB)  # cancellation policy agreed at acceptance
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[str | None] = mapped_column(String(10))  # customer | staff
    cancel_reason: Mapped[str | None] = mapped_column(String(300))
    kept_cents: Mapped[int | None] = mapped_column(BigInteger)  # kept under the policy (or as decided by staff)
