import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from app.core.schemas import Schema
from app.models.enums import MerchantStatus, PaymentMethod, PaymentState, ReaderStatus, RefundState
from app.modules.orders.schemas import Approval


# ---------- merchant account ----------
class MerchantAccountOut(Schema):
    id: uuid.UUID
    restaurant_id: uuid.UUID
    provider: str
    provider_account_id: str
    livemode: bool
    status: MerchantStatus
    charges_enabled: bool
    payouts_enabled: bool
    details_submitted: bool
    requirements_due: list[str]
    disabled_reason: str | None
    platform_fee_bps: int
    platform_fee_fixed_cents: int
    synced_at: datetime | None


class PaymentsStatusOut(Schema):
    """What the admin and terminal need to know about card acceptance."""
    card_provider_configured: bool
    test_mode: bool
    merchant_account: MerchantAccountOut | None


class LinkOut(Schema):
    url: str


# ---------- location settings ----------
class PaymentSettingsOut(Schema):
    location_id: uuid.UUID
    cash_enabled: bool
    card_enabled: bool
    tips_enabled: bool
    tip_percentages: list[int]
    tip_custom_allowed: bool
    receipt_header: str | None
    receipt_footer: str | None


class PaymentSettingsIn(Schema):
    cash_enabled: bool | None = None
    card_enabled: bool | None = None
    tips_enabled: bool | None = None
    tip_percentages: list[int] | None = Field(default=None, max_length=4)
    tip_custom_allowed: bool | None = None
    receipt_header: str | None = Field(default=None, max_length=300)
    receipt_footer: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _check(self):
        if self.tip_percentages is not None and any(p < 1 or p > 50 for p in self.tip_percentages):
            raise ValueError("tip percentages must be between 1 and 50")
        return self


# ---------- readers ----------
class ReaderOut(Schema):
    id: uuid.UUID
    location_id: uuid.UUID
    provider_reader_id: str
    label: str
    device_type: str | None
    serial_number: str | None
    status: ReaderStatus
    is_simulated: bool
    is_active: bool
    last_seen_at: datetime | None
    synced_at: datetime | None


class ReaderCreate(Schema):
    location_id: uuid.UUID
    registration_code: str = Field(min_length=3, max_length=80)
    label: str = Field(min_length=1, max_length=100)


class ReaderPatch(Schema):
    label: str | None = Field(default=None, min_length=1, max_length=100)


class DefaultReaderIn(Schema):
    reader_id: uuid.UUID | None


# ---------- payments ----------
class PaymentCreate(Schema):
    client_payment_id: str = Field(min_length=8, max_length=64)  # idempotency: retries return the same payment
    method: Literal[PaymentMethod.CASH, PaymentMethod.CARD_PRESENT, PaymentMethod.GIFT_CARD]
    amount_cents: int = Field(gt=0, le=10_000_000)
    tip_cents: int = Field(default=0, ge=0, le=10_000_000)
    tendered_cents: int | None = Field(default=None, gt=0, le=10_000_000)  # cash
    reader_id: uuid.UUID | None = None  # card: defaults to the terminal's reader
    split_label: str | None = Field(default=None, max_length=60)
    gift_card_code: str | None = Field(default=None, max_length=64)  # gift card: the number (scanned or typed)


class SimulateIn(Schema):
    card: Literal["visa", "mastercard", "declined", "insufficient_funds", "interac"] = "visa"


class RefundOut(Schema):
    id: uuid.UUID
    payment_id: uuid.UUID
    amount_cents: int
    rounding_cents: int = 0  # cash: cash handed back = amount + rounding
    state: RefundState
    reason: str
    provider_ref: str | None
    failure_code: str | None
    failure_message: str | None
    employee_id: uuid.UUID | None
    approved_by_employee_id: uuid.UUID | None
    created_at: datetime
    succeeded_at: datetime | None


class PaymentOut(Schema):
    id: uuid.UUID
    order_id: uuid.UUID
    location_id: uuid.UUID
    method: PaymentMethod
    state: PaymentState
    currency: str
    amount_cents: int
    tip_cents: int
    refunded_cents: int
    tendered_cents: int | None
    change_cents: int | None
    rounding_cents: int = 0  # cash: the 5-cent rounding (cash taken = amount + tip + rounding)
    split_label: str | None
    provider: str | None
    provider_ref: str | None
    reader_id: uuid.UUID | None
    livemode: bool | None
    failure_code: str | None
    failure_message: str | None
    card_brand: str | None
    card_last4: str | None
    card_funding: str | None
    card_network: str | None
    wallet: str | None
    entry_mode: str | None
    employee_id: uuid.UUID | None
    device_id: uuid.UUID | None
    created_at: datetime
    succeeded_at: datetime | None
    refunds: list[RefundOut]


class PaymentResult(Schema):
    payment: PaymentOut
    order: dict  # OrderOut, typed in the router to avoid an import cycle


class RefundCreate(Schema):
    client_refund_id: str = Field(min_length=8, max_length=64)
    amount_cents: int = Field(gt=0, le=10_000_000)
    reason: str = Field(min_length=2, max_length=200)
    reader_id: uuid.UUID | None = None  # Interac debit refunds need the card at a reader
    approval: Approval | None = None


class TransactionOut(PaymentOut):
    order_number: int = 0
    employee_name: str | None = None


class TransactionPage(Schema):
    items: list[TransactionOut]
    total: int
    totals: dict[str, int]


# ---------- split bills ----------
class SplitIn(Schema):
    mode: Literal["even", "items", "seats"]
    ways: int | None = Field(default=None, ge=2, le=50)
    item_ids: list[uuid.UUID] = Field(default=[], max_length=200)


class SplitShare(Schema):
    label: str
    amount_cents: int
    item_ids: list[uuid.UUID] = []


class SplitOut(Schema):
    balance_due_cents: int
    shares: list[SplitShare]
