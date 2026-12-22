import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import EmailStr, Field

from app.core.schemas import Schema

ClientId = Annotated[str, Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
Cents = Annotated[int, Field(ge=0, le=100_000_000)]
# at least 128 random bits, URL-safe base64 (the tablet makes 16 random bytes: 22 characters)
ReceiptToken = Annotated[str, Field(min_length=22, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


class KitIn(Schema):
    """Ask for a fresh offline kit. ``next_number`` is the next order number the tablet would use from its current
    block: the block is kept while it still has room, so numbers are not skipped needlessly."""
    kit_id: uuid.UUID | None = None
    next_number: int | None = Field(default=None, ge=1)


class OfflineModifierIn(Schema):
    modifier_id: uuid.UUID | None = None
    group_name: str = Field(max_length=120)
    name: str = Field(max_length=120)
    price_delta_cents: int = Field(ge=-10_000_000, le=10_000_000)


class OfflineItemIn(Schema):
    product_id: uuid.UUID | None = None
    variant_id: uuid.UUID | None = None
    tax_category_id: uuid.UUID
    name: str = Field(min_length=1, max_length=160)
    variant_name: str | None = Field(default=None, max_length=80)
    unit_price_cents: Cents
    modifiers: list[OfflineModifierIn] = Field(default_factory=list, max_length=40)
    quantity: int = Field(ge=1, le=999)
    notes: str | None = Field(default=None, max_length=300)
    line_total_cents: Cents


class OfflineTaxIn(Schema):
    tax_rate_id: uuid.UUID | None = None
    name: str = Field(max_length=40)
    rate_percent: Decimal = Field(ge=0, le=100)
    taxable_cents: Cents
    amount_cents: Cents


class OfflineCashIn(Schema):
    client_payment_id: ClientId
    amount_cents: Annotated[int, Field(gt=0, le=100_000_000)]
    rounding_cents: int = Field(ge=-2, le=2)
    tendered_cents: Cents
    change_cents: Cents


class OrderEvent(Schema):
    """A cash sale made offline: paid in full, so it arrives closed."""
    type: Literal["order"]
    id: ClientId  # the order's client id
    order_number: int = Field(ge=1)
    employee_id: uuid.UUID
    opened_at: datetime
    closed_at: datetime
    dine_option: Literal["here", "to_go"] | None = None
    customer_name: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=500)
    items: list[OfflineItemIn] = Field(min_length=1, max_length=200)
    subtotal_cents: Cents
    tax_cents: Cents
    total_cents: Cents
    taxes: list[OfflineTaxIn] = Field(default_factory=list, max_length=10)
    payment: OfflineCashIn
    # the drawer the cash went into: one opened online (its id) or one opened offline (the tablet's id for it)
    drawer_session_id: uuid.UUID | None = None
    drawer_client_id: ClientId | None = None
    # the receipt code the tablet showed as a QR code; the order keeps only its hash
    receipt_token: ReceiptToken | None = None


class ReceiptEmailEvent(Schema):
    """An email address taken at the till for a sale's receipt, sent once the sale has uploaded."""
    type: Literal["receipt_email"]
    id: ClientId
    order_id: ClientId  # the sale's client id; the sale goes first in the queue
    email: EmailStr
    receipt_token: ReceiptToken | None = None  # for the link in the email


class DrawerOpenEvent(Schema):
    type: Literal["drawer_open"]
    id: ClientId  # the drawer's client id
    employee_id: uuid.UUID
    opened_at: datetime
    opening_float_cents: Cents


class DrawerCloseEvent(Schema):
    type: Literal["drawer_close"]
    id: ClientId  # the close's own client id
    drawer_session_id: uuid.UUID | None = None
    drawer_client_id: ClientId | None = None
    employee_id: uuid.UUID
    closed_at: datetime
    counted_cents: Cents
    count_detail: dict[str, int] | None = None
    notes: str | None = Field(default=None, max_length=300)


SyncEvent = Annotated[OrderEvent | DrawerOpenEvent | DrawerCloseEvent | ReceiptEmailEvent, Field(discriminator="type")]


class SyncIn(Schema):
    kit_id: uuid.UUID
    events: list[SyncEvent] = Field(min_length=1, max_length=50)  # in the order they happened


class SyncResult(Schema):
    id: str
    type: str
    status: Literal["saved", "duplicate", "rejected"]
    order_id: uuid.UUID | None = None
    order_number: int | None = None
    drawer_session_id: uuid.UUID | None = None
    note: str | None = None
    code: str | None = None
    message: str | None = None


class SyncOut(Schema):
    results: list[SyncResult]
    saved: int
    duplicates: int
    rejected: int


class FlaggedOrderOut(Schema):
    """An offline sale the server kept with a note (prices changed, renumbered, sold after the 72-hour limit...)."""
    id: uuid.UUID
    order_number: int
    customer_name: str | None
    total_cents: int
    closed_at: datetime | None
    synced_at: datetime | None
    sync_note: str


class ReceiptEmailOut(Schema):
    """An email receipt taken on the offline tablet, and what became of it."""
    id: uuid.UUID
    order_number: int | None
    to_address: str
    status: str
    error: str | None
    created_at: datetime
    sent_at: datetime | None


class OfflineStatusOut(Schema):
    """For the back office: the location's offline tablet and its uploads."""
    device_id: uuid.UUID | None
    device_name: str | None
    kit_issued_at: datetime | None
    kit_valid_until: datetime | None
    number_start: int | None
    number_end: int | None
    last_sync_at: datetime | None
    offline_orders_7d: int
    recent_syncs: list[dict]
    flagged_orders: list[FlaggedOrderOut]
    receipt_emails: list[ReceiptEmailOut]
