import uuid
from typing import Literal
from datetime import datetime
from decimal import Decimal

from pydantic import Field, model_validator

from app.core.schemas import Pin, Schema
from app.models.enums import (
    DiscountType, FulfillmentStatus, FulfillmentType, OnlineState, OrderChannel, OrderItemStatus, OrderStatus,
    PaymentStatus, VoidCode,
)


class Approval(Schema):
    """Manager override: PIN of an employee who holds the required permission at this location."""
    pin: Pin


class ItemModifierIn(Schema):
    modifier_id: uuid.UUID


class ItemIn(Schema):
    product_id: uuid.UUID
    variant_id: uuid.UUID | None = None
    quantity: int = Field(default=1, ge=1, le=999)
    modifiers: list[ItemModifierIn] = []
    notes: str | None = Field(default=None, max_length=300)
    seat: int | None = Field(default=None, ge=1, le=100)
    course: int | None = Field(default=None, ge=1, le=10)


DineOption = Literal["here", "to_go"]


class OrderCreate(Schema):
    client_order_id: str | None = Field(default=None, min_length=8, max_length=64)
    channel: OrderChannel
    table_id: uuid.UUID | None = None
    guest_count: int | None = Field(default=None, ge=1, le=500)
    customer_name: str | None = Field(default=None, max_length=120)
    customer_phone: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=1000)
    dine_option: DineOption | None = None  # counter (takeout) orders: eat here or to go
    items: list[ItemIn] = Field(default=[], max_length=200)


class OrderPatch(Schema):
    table_id: uuid.UUID | None = None
    guest_count: int | None = Field(default=None, ge=1, le=500)
    customer_name: str | None = Field(default=None, max_length=120)
    customer_phone: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=1000)
    dine_option: DineOption | None = None


class AddItemsIn(Schema):
    items: list[ItemIn] = Field(min_length=1, max_length=200)


class ItemPatch(Schema):
    quantity: int | None = Field(default=None, ge=1, le=999)
    notes: str | None = Field(default=None, max_length=300)
    seat: int | None = Field(default=None, ge=1, le=100)
    course: int | None = Field(default=None, ge=1, le=10)


class VoidIn(Schema):
    reason: str = Field(min_length=2, max_length=200)
    code: VoidCode | None = None  # Phase 7b: why, for order accuracy (the POS asks for it on sent items)
    approval: Approval | None = None


class RemakeIn(Schema):
    code: VoidCode
    note: str | None = Field(default=None, max_length=200)
    approval: Approval | None = None


class DiscountIn(Schema):
    type: DiscountType
    value: Decimal = Field(gt=0, max_digits=12, decimal_places=4)
    reason: str = Field(min_length=2, max_length=200)
    approval: Approval | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.type == DiscountType.PERCENT and self.value > 100:
            raise ValueError("percent discount cannot exceed 100")
        if self.type == DiscountType.AMOUNT and self.value != self.value.to_integral_value():
            raise ValueError("amount discount is in whole cents")
        return self


class RemoveDiscountIn(Schema):
    approval: Approval | None = None


class TransferIn(Schema):
    server_employee_id: uuid.UUID | None = None
    table_id: uuid.UUID | None = None
    approval: Approval | None = None


class ItemModifierOut(Schema):
    id: uuid.UUID
    modifier_id: uuid.UUID | None
    group_name: str
    name: str
    price_delta_cents: int


class ItemOut(Schema):
    id: uuid.UUID
    product_id: uuid.UUID | None
    variant_id: uuid.UUID | None
    tax_category_id: uuid.UUID
    name: str
    variant_name: str | None
    unit_price_cents: int
    modifiers_cents: int
    quantity: int
    line_total_cents: int
    notes: str | None
    seat: int | None
    course: int | None
    status: OrderItemStatus
    sent_at: datetime | None
    voided_at: datetime | None
    void_reason: str | None
    void_code: VoidCode | None = None
    created_at: datetime
    modifiers: list[ItemModifierOut]
    gift_card_id: uuid.UUID | None = None  # a gift card sold on this line


class TaxOut(Schema):
    tax_rate_id: uuid.UUID | None
    name: str
    rate_percent: Decimal
    taxable_cents: int
    amount_cents: int


class OrderOut(Schema):
    id: uuid.UUID
    location_id: uuid.UUID
    order_number: int
    client_order_id: str | None
    channel: OrderChannel
    status: OrderStatus
    payment_status: PaymentStatus
    table_id: uuid.UUID | None
    server_employee_id: uuid.UUID | None
    created_by_employee_id: uuid.UUID | None
    device_id: uuid.UUID | None
    customer_name: str | None
    customer_phone: str | None
    dine_option: str | None
    guest_count: int | None
    notes: str | None
    discount_type: DiscountType | None
    discount_value: Decimal | None
    discount_reason: str | None
    subtotal_cents: int
    discount_cents: int
    tax_cents: int
    total_cents: int
    paid_cents: int
    tip_cents: int
    refunded_cents: int
    balance_due_cents: int
    gift_card_cents: int = 0  # gift cards sold on the order (in the total, not taxed)
    fulfillment_status: FulfillmentStatus = FulfillmentStatus.NONE
    is_rush: bool = False
    ready_at: datetime | None = None
    picked_up_at: datetime | None = None
    # Customer orders (online, phone, QR)
    online_state: OnlineState | None = None
    fulfillment_type: FulfillmentType | None = None
    customer_email: str | None = None
    customer_id: uuid.UUID | None = None
    loyalty_reward: bool = False
    promo_code_id: uuid.UUID | None = None
    payment_choice: str | None = None
    scheduled_for: datetime | None = None
    promised_at: datetime | None = None
    fire_at: datetime | None = None
    accepted_at: datetime | None = None
    reject_reason: str | None = None
    delivery_address: dict | None = None
    delivery_fee_cents: int = 0
    # sold offline on a tablet and uploaded later (quick service part 3)
    synced_at: datetime | None = None
    sync_note: str | None = None
    truck_stop_id: uuid.UUID | None = None  # the truck stop it was sold at (quick service part 2)
    opened_at: datetime
    closed_at: datetime | None
    voided_at: datetime | None
    void_reason: str | None
    version: int
    updated_at: datetime
    items: list[ItemOut]
    taxes: list[TaxOut]


class OrderSummaryOut(Schema):
    id: uuid.UUID
    location_id: uuid.UUID
    order_number: int
    channel: OrderChannel
    status: OrderStatus
    payment_status: PaymentStatus
    table_id: uuid.UUID | None
    server_employee_id: uuid.UUID | None
    customer_name: str | None
    guest_count: int | None
    total_cents: int
    paid_cents: int
    tip_cents: int
    item_count: int = 0
    fulfillment_status: FulfillmentStatus = FulfillmentStatus.NONE
    is_rush: bool = False
    ready_at: datetime | None = None
    online_state: OnlineState | None = None
    fulfillment_type: FulfillmentType | None = None
    scheduled_for: datetime | None = None
    promised_at: datetime | None = None
    synced_at: datetime | None = None  # sold offline, uploaded at this time
    sync_note: str | None = None
    truck_stop_id: uuid.UUID | None = None  # the truck stop it was sold at (quick service part 2)
    opened_at: datetime
    closed_at: datetime | None
    updated_at: datetime


class OrderPage(Schema):
    items: list[OrderSummaryOut]
    total: int
