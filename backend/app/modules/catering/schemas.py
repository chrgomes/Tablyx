import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import EmailStr, Field, field_validator, model_validator

from app.core.schemas import Cents, Schema
from app.models.catering import DIETARY_TAGS
from app.models.enums import (
    CateringPricing,
    CateringStatus,
    DiscountType,
    FulfillmentStatus,
    FulfillmentType,
    OrderStatus,
    PaymentMethod,
    PaymentState,
    PaymentStatus,
)
from app.modules.online.schemas import AddressIn, Url, normalize_phone
from app.modules.orders.schemas import ItemModifierIn

Keep = Literal["none", "deposit", "all", "percent"]


# ---------- settings ----------
class PolicyTier(Schema):
    min_hours: int = Field(ge=0, le=24 * 365)
    keep: Keep
    percent: int | None = Field(default=None, ge=0, le=100)

    @model_validator(mode="after")
    def _percent(self):
        if self.keep == "percent" and self.percent is None:
            raise ValueError("Give the percentage kept")
        if self.keep != "percent":
            self.percent = None
        return self


def check_policy(tiers: list[PolicyTier]) -> list[PolicyTier]:
    hours = [t.min_hours for t in tiers]
    if len(set(hours)) != len(hours):
        raise ValueError("Each cancellation tier needs a different notice")
    if 0 not in hours:
        raise ValueError("Add a tier for cancellations with no notice (0 hours)")
    return sorted(tiers, key=lambda t: -t.min_hours)


class CateringSettingsIn(Schema):
    enabled: bool = False
    accept_requests: bool = True
    min_notice_hours: int = Field(default=48, ge=0, le=24 * 60)
    max_days_ahead: int = Field(default=180, ge=1, le=730)
    min_guests: int = Field(default=10, ge=1, le=10000)
    deposit_percent: int = Field(default=25, ge=0, le=100)
    balance_due_days: int = Field(default=3, ge=0, le=90)
    quote_valid_days: int = Field(default=7, ge=1, le=90)
    production_lead_minutes: int = Field(default=180, ge=15, le=24 * 60)
    delivery_enabled: bool = True
    delivery_fee_cents: Cents = 0
    delivery_minutes: int = Field(default=30, ge=0, le=240)
    cancellation_policy: list[PolicyTier] = Field(min_length=1, max_length=8)
    terms: str | None = Field(default=None, max_length=4000)
    notify_email: EmailStr | None = None

    @field_validator("cancellation_policy")
    @classmethod
    def _policy(cls, v: list[PolicyTier]) -> list[PolicyTier]:
        return check_policy(v)


class CateringSettingsOut(CateringSettingsIn):
    location_id: uuid.UUID
    request_url: str | None  # the customer request form, when online ordering has an address
    email_configured: bool


# ---------- packages ----------
class PackageItemIn(Schema):
    product_id: uuid.UUID | None = None
    name: str | None = Field(default=None, max_length=160)  # defaults to the product's name
    quantity: Decimal = Field(gt=0, le=1000, max_digits=8, decimal_places=3)


class PackageIn(Schema):
    restaurant_id: uuid.UUID
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    pricing: CateringPricing = CateringPricing.PER_PERSON
    price_cents: Cents
    serves: int | None = Field(default=None, ge=1, le=1000)
    min_quantity: int = Field(default=1, ge=1, le=10000)
    tax_category_id: uuid.UUID
    dietary_tags: list[str] = Field(default=[], max_length=len(DIETARY_TAGS))
    image_url: Url | None = None
    is_active: bool = True
    sort_order: int = 0
    items: list[PackageItemIn] = Field(default=[], max_length=50)

    @field_validator("dietary_tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        bad = [t for t in v if t not in DIETARY_TAGS]
        if bad:
            raise ValueError(f"Unknown dietary tag: {bad[0]}")
        return sorted(set(v), key=DIETARY_TAGS.index)

    @model_validator(mode="after")
    def _serves(self):
        if self.pricing == CateringPricing.PER_PACKAGE and not self.serves:
            raise ValueError("Say how many people one package serves")
        return self


class PackageItemOut(Schema):
    id: uuid.UUID
    product_id: uuid.UUID | None
    name: str
    quantity: Decimal


class PackageOut(Schema):
    id: uuid.UUID
    restaurant_id: uuid.UUID
    name: str
    description: str | None
    pricing: CateringPricing
    price_cents: int
    serves: int | None
    min_quantity: int
    tax_category_id: uuid.UUID
    dietary_tags: list[str]
    image_url: str | None
    is_active: bool
    sort_order: int
    items: list[PackageItemOut]


# ---------- event lines (the custom menu) ----------
class LineIn(Schema):
    kind: Literal["package", "product", "custom"]
    package_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None
    variant_id: uuid.UUID | None = None
    modifiers: list[ItemModifierIn] = Field(default=[], max_length=50)
    name: str | None = Field(default=None, max_length=160)  # custom lines
    unit_price_cents: Cents | None = None  # custom lines
    tax_category_id: uuid.UUID | None = None  # custom lines (default: prepared food)
    quantity: int = Field(ge=1, le=10000)
    notes: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _kind(self):
        if self.kind == "package" and not self.package_id:
            raise ValueError("Choose a package")
        if self.kind == "product" and not self.product_id:
            raise ValueError("Choose a product")
        if self.kind == "custom" and (not self.name or self.unit_price_cents is None):
            raise ValueError("A custom line needs a name and a price")
        return self


class Dietary(Schema):
    counts: dict[str, int] = {}
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("counts")
    @classmethod
    def _counts(cls, v: dict[str, int]) -> dict[str, int]:
        out = {}
        for k, n in v.items():
            if k not in DIETARY_TAGS:
                raise ValueError(f"Unknown dietary requirement: {k}")
            if not 0 <= n <= 10000:
                raise ValueError("Enter a number of guests")
            if n:
                out[k] = n
        return out


class EventDetailsIn(Schema):
    event_name: str | None = Field(default=None, max_length=160)
    event_at: datetime
    serve_at: datetime | None = None  # pickup time / delivery arrival; defaults to the event start
    guest_count: int = Field(ge=1, le=10000)
    fulfillment: Literal["pickup", "delivery"] = "pickup"
    address: AddressIn | None = None
    contact_name: str = Field(min_length=1, max_length=120)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=40)
    company: str | None = Field(default=None, max_length=160)
    event_instructions: str | None = Field(default=None, max_length=4000)
    dietary: Dietary = Dietary()

    @field_validator("contact_phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        return normalize_phone(v)

    @model_validator(mode="after")
    def _check(self):
        if self.fulfillment == "delivery" and self.address is None:
            raise ValueError("A delivery address is required")
        if self.serve_at is None:
            self.serve_at = self.event_at
        if self.serve_at > self.event_at:
            raise ValueError("The food must arrive by the start of the event")
        return self


class EventCreate(EventDetailsIn):
    location_id: uuid.UUID
    lines: list[LineIn] = Field(default=[], max_length=200)
    internal_notes: str | None = Field(default=None, max_length=4000)


class EventPatch(EventDetailsIn):
    internal_notes: str | None = Field(default=None, max_length=4000)
    deposit_percent: int | None = Field(default=None, ge=0, le=100)


class LinesIn(Schema):
    lines: list[LineIn] = Field(max_length=200)
    discount_type: DiscountType | None = None
    discount_value: Decimal | None = Field(default=None, ge=0)
    delivery_fee_cents: Cents | None = None  # None: the location's catering delivery fee


class ReasonIn(Schema):
    reason: str = Field(min_length=1, max_length=300)


class CancelIn(ReasonIn):
    keep_cents: Cents | None = None  # staff may keep less than the policy says (never more than paid + owed)


class QuoteAcceptIn(Schema):
    name: str = Field(min_length=2, max_length=120)  # the customer types their name
    agree: bool

    @field_validator("agree")
    @classmethod
    def _agree(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Please accept the quote terms and cancellation policy")
        return v


# ---------- output ----------
class LineOut(Schema):
    id: uuid.UUID
    kind: Literal["package", "product", "custom"]
    package_id: uuid.UUID | None
    product_id: uuid.UUID | None
    variant_id: uuid.UUID | None = None
    modifier_ids: list[uuid.UUID] = []  # to send the line back unchanged
    tax_category_id: uuid.UUID | None = None
    name: str
    variant_name: str | None
    modifiers: list[str]
    unit_price_cents: int
    modifiers_cents: int
    quantity: int
    line_total_cents: int
    notes: str | None
    components: list[dict]
    status: str


class PaymentLineOut(Schema):
    id: uuid.UUID
    method: PaymentMethod
    state: PaymentState
    amount_cents: int
    tip_cents: int
    refunded_cents: int
    card_brand: str | None
    card_last4: str | None
    created_at: datetime


class CateringTaxOut(Schema):
    name: str
    amount_cents: int


class CancelPreviewOut(Schema):
    hours_notice: float
    tier: PolicyTier | None  # None before the quote was accepted: nothing is kept
    total_cents: int
    paid_cents: int
    keep_cents: int
    refund_cents: int  # paid above what is kept
    online_refund_cents: int  # refunded to the customer's card automatically
    in_person_refund_cents: int  # to refund at the POS
    owed_cents: int  # kept above what was paid (the customer still owes it)


class EventOut(Schema):
    id: uuid.UUID
    location_id: uuid.UUID
    location_name: str
    order_id: uuid.UUID
    order_number: int
    status: CateringStatus
    stage: str  # draft, quoted, accepted, confirmed, in_production, ready, completed, cancelled, declined, expired
    source: str
    event_name: str | None
    event_at: datetime
    serve_at: datetime
    ready_at: datetime | None
    fire_at: datetime | None
    guest_count: int
    fulfillment: FulfillmentType
    address: dict | None
    contact_name: str
    contact_email: str | None
    contact_phone: str | None
    company: str | None
    event_instructions: str | None
    dietary: Dietary
    internal_notes: str | None = None
    lines: list[LineOut]
    subtotal_cents: int
    discount_type: DiscountType | None
    discount_value: Decimal | None
    discount_cents: int
    delivery_fee_cents: int
    taxes: list[CateringTaxOut]
    tax_cents: int
    total_cents: int
    paid_cents: int
    tip_cents: int
    balance_cents: int
    deposit_percent: int
    deposit_cents: int
    deposit_paid: bool
    deposit_due_cents: int  # still needed to confirm
    balance_due_at: datetime | None
    overdue: bool
    payment_status: PaymentStatus
    order_status: OrderStatus
    fulfillment_status: FulfillmentStatus
    quote_version: int
    quote_sent_at: datetime | None
    quote_expires_at: datetime | None
    accepted_at: datetime | None
    accepted_by: str | None
    confirmed_at: datetime | None
    policy: list[PolicyTier]
    terms: str | None
    cancelled_at: datetime | None
    cancelled_by: str | None
    cancel_reason: str | None
    kept_cents: int | None
    refund_owed_cents: int  # cancelled: still to refund at the POS
    payments: list[PaymentLineOut]
    customer_url: str | None = None  # staff only: the customer's private link
    created_at: datetime


class EventSummaryOut(Schema):
    id: uuid.UUID
    location_id: uuid.UUID
    order_id: uuid.UUID
    order_number: int
    status: CateringStatus
    stage: str
    source: str
    event_name: str | None
    event_at: datetime
    serve_at: datetime
    guest_count: int
    fulfillment: FulfillmentType
    contact_name: str
    company: str | None
    total_cents: int
    paid_cents: int
    balance_cents: int
    deposit_cents: int
    deposit_paid: bool
    deposit_due_cents: int
    balance_due_at: datetime | None
    overdue: bool
    quote_expires_at: datetime | None
    contact_phone: str | None
    created_at: datetime


class ProductionLine(Schema):
    product_id: uuid.UUID | None
    name: str
    quantity: int
    station: str | None
    events: list[int]  # order numbers


class ProductionEvent(Schema):
    id: uuid.UUID
    order_id: uuid.UUID
    order_number: int
    stage: str
    event_name: str | None
    contact_name: str
    company: str | None
    guest_count: int
    fulfillment: FulfillmentType
    serve_at: datetime
    ready_at: datetime | None
    fire_at: datetime | None
    address: dict | None
    dietary: Dietary
    event_instructions: str | None
    balance_cents: int
    lines: list[LineOut]


class ProductionOut(Schema):
    date: str
    timezone: str
    events: list[ProductionEvent]
    prep: list[ProductionLine]


# ---------- public ----------
class PublicPackageOut(Schema):
    id: uuid.UUID
    name: str
    description: str | None
    pricing: CateringPricing
    price_cents: int
    serves: int | None
    min_quantity: int
    dietary_tags: list[str]
    image_url: str | None
    includes: list[str]


class PublicCateringOut(Schema):
    store_name: str
    accepting: bool
    min_notice_hours: int
    max_days_ahead: int
    min_guests: int
    deposit_percent: int
    delivery_enabled: bool
    delivery_fee_cents: int
    policy: list[PolicyTier]
    terms: str | None
    packages: list[PublicPackageOut]
    dietary_tags: list[str]


class RequestLineIn(Schema):
    package_id: uuid.UUID
    quantity: int = Field(ge=1, le=10000)
    notes: str | None = Field(default=None, max_length=300)


class CateringRequestIn(EventDetailsIn):
    client_request_id: str = Field(min_length=8, max_length=64)
    contact_email: EmailStr
    packages: list[RequestLineIn] = Field(default=[], max_length=30)
    message: str | None = Field(default=None, max_length=4000)  # anything else (custom menu ideas, budget...)


class CateringRequestOut(Schema):
    order_number: int
    token: str
    url: str


class PublicEventOut(Schema):
    """What the customer sees on their private catering page."""
    store_name: str
    store_phone: str | None
    store_address: str
    brand_color: str | None
    logo_url: str | None
    order_number: int
    stage: str
    status: CateringStatus
    event_name: str | None
    event_at: datetime
    serve_at: datetime
    guest_count: int
    fulfillment: FulfillmentType
    address: dict | None
    contact_name: str
    contact_email: str | None
    contact_phone: str | None
    company: str | None
    event_instructions: str | None
    dietary: Dietary
    lines: list[LineOut]
    subtotal_cents: int
    discount_cents: int
    delivery_fee_cents: int
    taxes: list[CateringTaxOut]
    tax_cents: int
    total_cents: int
    paid_cents: int
    balance_cents: int
    deposit_percent: int
    deposit_cents: int
    deposit_due_cents: int
    balance_due_at: datetime | None
    quote_version: int
    quote_expires_at: datetime | None
    accepted_at: datetime | None
    accepted_by: str | None
    policy: list[PolicyTier]
    terms: str | None
    cancelled_at: datetime | None
    kept_cents: int | None
    can_accept: bool
    can_pay: bool
    can_cancel: bool
    pay_online: bool
    timezone: str
    payments: list[PaymentLineOut]


class PayIn(Schema):
    what: Literal["deposit", "balance"]


class PaymentStartOut(Schema):
    client_secret: str
    publishable_key: str
    account: str
    amount_cents: int
