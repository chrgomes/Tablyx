import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import EmailStr, Field, StringConstraints, field_validator, model_validator

from app.core.schemas import Cents, Color, Schema
from app.models.enums import (
    AcceptMode, AssistanceKind, AssistanceStatus, DeliveryProviderCode, DeliveryStatus, DiscountType,
    FulfillmentStatus, FulfillmentType, NotificationChannel, NotificationStatus, OnlineState, OrderStatus,
    PaymentStatus, QrOrderMode,
)
from app.modules.online.hours import validate_hours

SLUG_RE = r"^[a-z0-9](?:[a-z0-9-]{1,78}[a-z0-9])$"
Slug = Annotated[str, StringConstraints(pattern=SLUG_RE, to_lower=True, strip_whitespace=True)]
PostalCode = Annotated[str, StringConstraints(pattern=r"^[A-Za-z]\d[A-Za-z][ -]?\d[A-Za-z]\d$", strip_whitespace=True)]
Province = Annotated[str, StringConstraints(pattern=r"^(AB|BC|MB|NB|NL|NS|NT|NU|ON|PE|QC|SK|YT)$", to_upper=True)]
Url = Annotated[str, StringConstraints(pattern=r"^https://\S+$", max_length=500)]
RESERVED_SLUGS = {"admin", "api", "pos", "kds", "expo", "takeout", "board", "order", "t", "track", "platform", "account"}


def normalize_phone(v: str | None) -> str | None:
    """Canadian / North American numbers to E.164 (+1XXXXXXXXXX); other countries must give +<country>."""
    if v is None or not v.strip():
        return None
    digits = re.sub(r"\D", "", v)
    if v.strip().startswith("+"):
        if not 8 <= len(digits) <= 15:
            raise ValueError("Enter a valid phone number")
        return "+" + digits
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] in "01":
        raise ValueError("Enter a 10-digit phone number")
    return "+1" + digits


# ---------- back office: storefront settings ----------
class StorefrontIn(Schema):
    slug: Slug
    enabled: bool = False
    display_name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    brand_color: Color | None = None
    logo_url: Url | None = None
    hero_image_url: Url | None = None
    pickup_enabled: bool = True
    delivery_enabled: bool = False
    accept_mode: AcceptMode = AcceptMode.AUTO
    hours: dict[str, list[list[str]]]
    prep_minutes: int = Field(default=20, ge=0, le=240)
    slot_minutes: int = Field(default=15, ge=5, le=120)
    days_ahead: int = Field(default=7, ge=0, le=30)
    max_orders_per_slot: int | None = Field(default=None, ge=1, le=500)
    paused_until: datetime | None = None
    pay_online: bool = True
    pay_in_store: bool = True
    tips_online: bool = True
    delivery_provider: DeliveryProviderCode = DeliveryProviderCode.OWN
    delivery_fee_cents: Cents = 0
    delivery_min_subtotal_cents: Cents = 0
    delivery_minutes: int = Field(default=30, ge=5, le=180)
    delivery_postal_prefixes: list[str] = Field(default=[], max_length=200)
    qr_enabled: bool = False
    qr_order_mode: QrOrderMode = QrOrderMode.SCAN
    qr_auto_send: bool = True
    qr_pay_online: bool = True
    qr_assistance: bool = True
    qr_session_minutes: int = Field(default=180, ge=15, le=720)
    notify_email: bool = True
    notify_sms: bool = False

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str) -> str:
        if v in RESERVED_SLUGS:
            raise ValueError("This address is reserved; choose another")
        return v

    @field_validator("hours")
    @classmethod
    def _hours(cls, v: dict) -> dict:
        return validate_hours(v)

    @field_validator("delivery_postal_prefixes")
    @classmethod
    def _prefixes(cls, v: list[str]) -> list[str]:
        out = []
        for p in v:
            p = p.strip().upper().replace(" ", "")[:3]
            if not re.fullmatch(r"[A-Z]\d[A-Z]", p):
                raise ValueError(f"{p!r} is not the start of a Canadian postal code (e.g. M5V)")
            out.append(p)
        return sorted(set(out))

    @model_validator(mode="after")
    def _check(self):
        if self.enabled and not (self.pickup_enabled or self.delivery_enabled):
            raise ValueError("Turn on pickup or delivery")
        if not (self.pay_online or self.pay_in_store):
            raise ValueError("Allow paying online, in store, or both")
        return self


class StorefrontOut(StorefrontIn):
    location_id: uuid.UUID
    public_url: str
    online_payments_ready: bool  # Stripe configured on the server and the restaurant's account can take payments
    email_configured: bool
    sms_configured: bool
    updated_at: datetime | None = None


# ---------- public: store, menu, cart ----------
class PublicStoreOut(Schema):
    slug: str
    name: str
    restaurant_name: str
    description: str | None
    brand_color: str | None
    logo_url: str | None
    hero_image_url: str | None
    address: str
    phone: str | None
    timezone: str
    hours: dict
    is_open: bool
    accepting_orders: bool  # enabled, not paused
    paused_until: datetime | None
    pickup_enabled: bool
    delivery_enabled: bool
    delivery_fee_cents: int
    delivery_min_subtotal_cents: int
    delivery_postal_prefixes: list[str]
    prep_minutes: int
    delivery_minutes: int
    courier_delivery: bool  # a courier service delivers: such orders are paid online
    pay_online: bool  # online card payments available now
    pay_in_store: bool
    tips_online: bool
    tip_percentages: list[int]
    stripe: dict | None  # {publishable_key, account} when paying online is possible
    # Truck stops (quick service part 2): ordering follows the stop; ``hours`` are not used then.
    stops_mode: bool = False
    current_stop: dict | None = None  # {place_name, address, notes, starts_at, ends_at}
    upcoming_stops: list[dict] = []
    pickup_address: str | None = None  # where pickup orders are collected now (the stop's address)


class CartModifierIn(Schema):
    modifier_id: uuid.UUID


class CartItemIn(Schema):
    product_id: uuid.UUID
    variant_id: uuid.UUID | None = None
    quantity: int = Field(default=1, ge=1, le=99)
    modifiers: list[CartModifierIn] = Field(default=[], max_length=50)
    notes: str | None = Field(default=None, max_length=200)


class AddressIn(Schema):
    line1: str = Field(min_length=3, max_length=200)
    line2: str | None = Field(default=None, max_length=200)
    city: str = Field(min_length=2, max_length=120)
    province: Province
    postal_code: PostalCode
    instructions: str | None = Field(default=None, max_length=300)

    @field_validator("postal_code")
    @classmethod
    def _postal(cls, v: str) -> str:
        v = v.upper().replace(" ", "").replace("-", "")
        return f"{v[:3]} {v[3:]}"


class ContactIn(Schema):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=40)
    sms_updates: bool = False

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        return normalize_phone(v)

    @model_validator(mode="after")
    def _sms(self):
        if self.sms_updates and not self.phone:
            raise ValueError("Add a phone number for text message updates")
        return self


class QuoteIn(Schema):
    items: list[CartItemIn] = Field(min_length=1, max_length=100)
    fulfillment: Literal["pickup", "delivery"] = "pickup"
    promo_code: str | None = Field(default=None, max_length=40)
    use_reward: bool = False  # signed-in customers: use a loyalty reward
    tip_cents: Cents = 0
    postal_code: PostalCode | None = None
    stop_id: uuid.UUID | None = None  # a food truck: the stop the order is for (its menu, prices and pickup times)


class CheckoutIn(QuoteIn):
    client_order_id: str = Field(min_length=8, max_length=64)
    scheduled_for: datetime | None = None  # None = as soon as possible
    contact: ContactIn
    address: AddressIn | None = None
    notes: str | None = Field(default=None, max_length=500)
    payment: Literal["online", "in_store"]

    @model_validator(mode="after")
    def _check(self):
        if self.fulfillment == "delivery" and self.address is None:
            raise ValueError("A delivery address is required")
        if self.payment == "in_store" and self.tip_cents:
            raise ValueError("Tips are added when paying online")
        return self


class QuoteLineOut(Schema):
    product_id: uuid.UUID
    name: str
    variant_name: str | None
    modifiers: list[str]
    quantity: int
    unit_price_cents: int
    line_total_cents: int


class QuoteOut(Schema):
    lines: list[QuoteLineOut]
    subtotal_cents: int
    discount_cents: int
    discount_label: str | None
    delivery_fee_cents: int
    tax_cents: int
    taxes: list[dict]
    tip_cents: int
    total_cents: int  # before tip
    charge_cents: int  # total + tip
    promo_error: str | None = None
    delivery_error: str | None = None
    reward_error: str | None = None
    reward_applied: bool = False
    loyalty: dict | None = None  # signed in: {"stamps", "stamps_required", "rewards_available", "reward_label"}


class TimeSlotDay(Schema):
    date: str
    times: list[datetime]


class SlotsOut(Schema):
    asap: datetime | None
    days: list[TimeSlotDay]


# ---------- public: tracking ----------
class TrackItemOut(Schema):
    name: str
    variant_name: str | None
    quantity: int
    modifiers: list[str]
    notes: str | None
    line_total_cents: int


class TrackDeliveryOut(Schema):
    provider: DeliveryProviderCode
    status: DeliveryStatus
    tracking_url: str | None
    courier_name: str | None
    dropoff_eta: datetime | None


class TrackOut(Schema):
    order_number: int
    store_slug: str
    store_name: str
    store_phone: str | None
    fulfillment_type: FulfillmentType | None
    online_state: OnlineState | None
    status: OrderStatus
    stage: str  # payment, received, accepted, preparing, ready, out_for_delivery, completed, rejected, canceled
    payment_status: PaymentStatus
    payment_choice: str | None
    fulfillment_status: FulfillmentStatus
    scheduled_for: datetime | None
    promised_at: datetime | None
    ready_at: datetime | None
    customer_name: str | None
    delivery_address: dict | None
    pickup_address: str | None = None  # the truck stop's place and address, or the location's address
    reject_reason: str | None
    items: list[TrackItemOut]
    subtotal_cents: int
    discount_cents: int
    delivery_fee_cents: int
    tax_cents: int
    tip_cents: int
    total_cents: int
    paid_cents: int
    balance_due_cents: int
    delivery: TrackDeliveryOut | None
    created_at: datetime
    can_cancel: bool
    can_pay: bool


class PaymentStartOut(Schema):
    client_secret: str
    publishable_key: str
    account: str
    amount_cents: int


class CheckoutOut(Schema):
    tracking_token: str
    order: TrackOut
    payment: PaymentStartOut | None
    payment_error: str | None = None  # the order is saved but the card payment could not start; retry from tracking


# ---------- customer accounts ----------
Password = Annotated[str, StringConstraints(min_length=10, max_length=200)]


class CustomerRegisterIn(Schema):
    email: EmailStr
    password: Password
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str | None = Field(default=None, max_length=80)
    phone: str | None = Field(default=None, max_length=40)
    marketing_opt_in: bool = False

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        return normalize_phone(v)


class CustomerLoginIn(Schema):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class CustomerPatch(Schema):
    first_name: str | None = Field(default=None, min_length=1, max_length=80)
    last_name: str | None = Field(default=None, max_length=80)
    phone: str | None = Field(default=None, max_length=40)
    marketing_opt_in: bool | None = None
    default_address: AddressIn | None = None

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        return normalize_phone(v)


class CustomerOut(Schema):
    id: uuid.UUID
    email: str
    first_name: str
    last_name: str | None
    phone: str | None
    marketing_opt_in: bool
    default_address: dict | None
    created_at: datetime


class CustomerTokenOut(Schema):
    access_token: str
    expires_at: datetime
    customer: CustomerOut


class HistoryOrderOut(Schema):
    order_number: int
    store_slug: str
    created_at: datetime
    fulfillment_type: FulfillmentType | None
    stage: str
    total_cents: int
    item_summary: str
    tracking_token: str
    reorder: list[CartItemIn]


# ---------- QR table ordering ----------
class TableOut(Schema):
    store: PublicStoreOut
    table_label: str
    qr_enabled: bool
    mode: QrOrderMode
    session_open: bool
    assistance: bool
    pay_online: bool


class TableSessionOut(Schema):
    session_token: str
    expires_at: datetime


class TableOrderOut(Schema):
    order_number: int | None
    items: list[TrackItemOut]
    subtotal_cents: int
    discount_cents: int
    tax_cents: int
    total_cents: int
    paid_cents: int
    balance_due_cents: int
    pending_count: int  # waiting for staff to send to the kitchen
    fulfillment_status: FulfillmentStatus | None


class TableItemsIn(Schema):
    client_round_id: str = Field(min_length=8, max_length=64)
    items: list[CartItemIn] = Field(min_length=1, max_length=50)
    name: str | None = Field(default=None, max_length=60)


class AssistIn(Schema):
    kind: AssistanceKind
    note: str | None = Field(default=None, max_length=200)


class TablePayIn(Schema):
    client_payment_id: str = Field(min_length=8, max_length=64)
    tip_cents: Cents = 0
    email: EmailStr | None = None


# ---------- back office ----------
class PromoIn(Schema):
    code: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{3,40}$", to_upper=True)]
    description: str | None = Field(default=None, max_length=200)
    discount_type: DiscountType
    value: Decimal = Field(gt=0, max_digits=12, decimal_places=4)
    max_discount_cents: Cents | None = None
    min_subtotal_cents: Cents = 0
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    max_redemptions: int | None = Field(default=None, ge=1)
    max_per_customer: int | None = Field(default=None, ge=1)
    location_ids: list[uuid.UUID] = []
    channels: list[Literal["pickup", "delivery", "pos"]] = Field(default=["pickup", "delivery"], min_length=1)
    is_active: bool = True

    @model_validator(mode="after")
    def _check(self):
        if self.discount_type == DiscountType.PERCENT and self.value > 100:
            raise ValueError("A percentage cannot be more than 100")
        if self.discount_type == DiscountType.AMOUNT and self.value != self.value.to_integral_value():
            raise ValueError("An amount is in whole cents")
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("The end must be after the start")
        return self


class PromoOut(PromoIn):
    id: uuid.UUID
    redemption_count: int
    created_at: datetime


class DeliveryIntegrationIn(Schema):
    """Credentials for the location's own courier-service account. Fields depend on the provider:
    Uber Direct: customer_id, client_id, client_secret, webhook_signing_key (optional).
    DoorDash Drive: developer_id, key_id, signing_secret, webhook_token (optional)."""
    credentials: dict[str, str] | None = None  # None keeps the stored credentials
    is_active: bool = True
    sandbox: bool = True
    pickup_instructions: str | None = Field(default=None, max_length=300)


class DeliveryIntegrationOut(Schema):
    id: uuid.UUID
    provider: DeliveryProviderCode
    is_active: bool
    sandbox: bool
    credential_hint: str | None
    pickup_instructions: str | None
    last_error: str | None
    verified_at: datetime | None
    webhook_url: str


class TableQrOut(Schema):
    table_id: uuid.UUID
    label: str
    area: str | None
    url: str | None
    session_open: bool
    session_id: uuid.UUID | None


class AssistanceOut(Schema):
    id: uuid.UUID
    table_id: uuid.UUID
    table_label: str
    kind: AssistanceKind
    note: str | None
    status: AssistanceStatus
    created_at: datetime


class DeliveryOut(Schema):
    id: uuid.UUID
    order_id: uuid.UUID
    provider: DeliveryProviderCode
    status: DeliveryStatus
    provider_status: str | None
    fee_cents: int | None
    tracking_url: str | None
    courier_name: str | None
    courier_phone: str | None
    pickup_eta: datetime | None
    dropoff_eta: datetime | None
    failure_reason: str | None
    updated_at: datetime


class NotificationOut(Schema):
    id: uuid.UUID
    order_id: uuid.UUID | None
    channel: NotificationChannel
    kind: str
    to_address: str
    status: NotificationStatus
    attempts: int
    error: str | None
    sent_at: datetime | None
    created_at: datetime


class AcceptIn(Schema):
    prep_minutes: int | None = Field(default=None, ge=0, le=240)


class RejectIn(Schema):
    reason: str = Field(min_length=2, max_length=200)


class OwnDeliveryStatusIn(Schema):
    status: Literal["picked_up", "delivered"]


class CustomerAdminOut(CustomerOut):
    order_count: int = 0
    last_order_at: datetime | None = None
