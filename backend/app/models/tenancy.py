import json
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TenantScoped, Timestamps, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import TenantStatus

# Sunday to Thursday 11:30 AM to 10 PM; Friday and Saturday 11:30 AM to midnight.
DEFAULT_BUSINESS_HOURS = {"0": ["11:30", "22:00"], "1": ["11:30", "22:00"], "2": ["11:30", "22:00"],
                          "3": ["11:30", "22:00"], "4": ["11:30", "24:00"], "5": ["11:30", "24:00"],
                          "6": ["11:30", "22:00"]}
DEFAULT_BUSINESS_HOURS_JSON = json.dumps(DEFAULT_BUSINESS_HOURS, separators=(",", ":"))


BUSINESS_TYPES = ("restaurant", "quick_service", "food_truck", "food_cart")
_QUICK = dict(counter_mode=True, fire_after_payment=True, ask_customer_name=True, show_floor=False, offline_cash=False,
              truck_stops=False)
BUSINESS_TYPE_DEFAULTS: dict[str, dict[str, bool]] = {
    "restaurant": dict(counter_mode=False, fire_after_payment=False, ask_customer_name=False, show_floor=True,
                       offline_cash=False, truck_stops=False),
    "quick_service": _QUICK, "food_truck": {**_QUICK, "truck_stops": True},
    "food_cart": {**_QUICK, "offline_cash": True},
}


class Tenant(UUIDPk, Timestamps, Base):
    """A restaurant company: the SaaS customer and the isolation boundary."""

    __tablename__ = "tenants"
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    status: Mapped[TenantStatus] = mapped_column(str_enum(TenantStatus), default=TenantStatus.TRIAL)
    plan_code: Mapped[str] = mapped_column(String(40), ForeignKey("plans.code"), default="growth")
    # Set by platform staff (Phase 8). Reactivation restores the status the tenant had before.
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspension_reason: Mapped[str | None] = mapped_column(String(500))
    status_before_suspension: Mapped[str | None] = mapped_column(String(32))
    # beta tester (8a.1): free until this date; billing (8b) starts after it
    beta_until: Mapped[date | None] = mapped_column(Date)
    country: Mapped[str] = mapped_column(String(2), default="CA")
    currency: Mapped[str] = mapped_column(String(3), default="CAD")
    timezone: Mapped[str] = mapped_column(String(64), default="America/Toronto")


class Restaurant(UUIDPk, Timestamps, TenantScoped, Base):
    """A restaurant brand / business under a tenant. A group may run several."""

    __tablename__ = "restaurants"
    name: Mapped[str] = mapped_column(String(200))
    legal_name: Mapped[str | None] = mapped_column(String(200))
    gst_hst_number: Mapped[str | None] = mapped_column(String(30))  # CRA Business Number + RT account
    qst_number: Mapped[str | None] = mapped_column(String(30))
    phone: Mapped[str | None] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(String(254))
    website: Mapped[str | None] = mapped_column(String(300))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    locations: Mapped[list["Location"]] = relationship(back_populates="restaurant")


class Location(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "locations"
    __table_args__ = (CheckConstraint(
        "business_type IN ('restaurant', 'quick_service', 'food_truck', 'food_cart')", name="business_type"),)
    restaurant_id: Mapped[uuid.UUID] = fk("restaurants.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(200))
    address_line1: Mapped[str | None] = mapped_column(String(200))
    address_line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(120))
    province: Mapped[str] = mapped_column(String(2))
    postal_code: Mapped[str | None] = mapped_column(String(10))
    phone: Mapped[str | None] = mapped_column(String(40))
    timezone: Mapped[str] = mapped_column(String(64), default="America/Toronto")
    # Operating hours that define the business day (Phase 7): weekday "0" (Monday) … "6" -> ["HH:MM", "HH:MM"]
    # or null when closed. A close at or before the open runs past midnight ("24:00" = midnight).
    business_hours: Mapped[dict] = mapped_column(JSONB, default=lambda: dict(DEFAULT_BUSINESS_HOURS),
                                                 server_default=text(f"'{DEFAULT_BUSINESS_HOURS_JSON}'::jsonb"))
    # Quick service (business types): what kind of business this location is, and how its POS works. The type only
    # picks starting values for the settings below (BUSINESS_TYPE_DEFAULTS); each can be changed on its own.
    business_type: Mapped[str] = mapped_column(String(20), default="restaurant", server_default="restaurant")
    # counter_mode: the POS opens on a new counter order
    counter_mode: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    fire_after_payment: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    ask_customer_name: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # optional prompt
    show_floor: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")  # tables on the POS
    # Cash-only offline mode on one tablet (quick service part 3); needs counter_mode.
    offline_cash: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Sells from truck stops (quick service part 2): online ordering, menus and reports follow the current stop.
    truck_stops: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    restaurant: Mapped[Restaurant] = relationship(back_populates="locations")


class TaxCategory(UUIDPk, Timestamps, TenantScoped, Base):
    """What kind of good a product is, for tax purposes (prepared food, alcohol, zero-rated...)."""

    __tablename__ = "tax_categories"
    __table_args__ = (UniqueConstraint("tenant_id", "code"),)
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)


class TaxRate(UUIDPk, Timestamps, TenantScoped, Base):
    """A tax charged at a location (GST, HST, PST, QST...) on given tax categories."""

    __tablename__ = "tax_rates"
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(40))
    rate_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Seeded defaults are flagged so the owner/accountant confirms them.
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)

    categories: Mapped[list["TaxRateCategory"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class TaxRateCategory(TenantScoped, Base):
    __tablename__ = "tax_rate_categories"
    tax_rate_id: Mapped[uuid.UUID] = pk_fk("tax_rates.id")
    tax_category_id: Mapped[uuid.UUID] = pk_fk("tax_categories.id")


class LocationCounter(TenantScoped, Base):
    """Atomic per-location sequences (order numbers)."""

    __tablename__ = "location_counters"
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)
