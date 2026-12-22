import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, Index, Integer, Numeric, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk, str_enum
from app.models.enums import (
    DiscountType, FulfillmentStatus, FulfillmentType, OnlineState, OrderChannel, OrderItemStatus, OrderStatus,
    PaymentStatus, VoidCode,
)


class Order(UUIDPk, Timestamps, TenantScoped, Base):
    """The central order record shared by every ordering channel."""

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "client_order_id"),
        UniqueConstraint("location_id", "order_number"),
        CheckConstraint("dine_option IN ('here', 'to_go')", name="dine_option"),
        CheckConstraint("total_cents >= 0", name="total_nonneg"),
        Index("ix_orders_online_state_fire_at", "online_state", "fire_at"),
        Index("ix_orders_location_closed", "location_id", "closed_at"),  # sales reports (Phase 7)
    )
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="RESTRICT")
    order_number: Mapped[int] = mapped_column(Integer)
    # Client-generated id: lets terminals retry (and later sync offline orders) without duplicates.
    client_order_id: Mapped[str | None] = mapped_column(String(64))
    channel: Mapped[OrderChannel] = mapped_column(str_enum(OrderChannel))
    status: Mapped[OrderStatus] = mapped_column(str_enum(OrderStatus), default=OrderStatus.OPEN, index=True)
    payment_status: Mapped[PaymentStatus] = mapped_column(str_enum(PaymentStatus), default=PaymentStatus.UNPAID)
    table_id: Mapped[uuid.UUID | None] = fk("dining_tables.id", nullable=True, ondelete="SET NULL")
    server_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    created_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    device_id: Mapped[uuid.UUID | None] = fk("devices.id", nullable=True, ondelete="SET NULL")
    customer_name: Mapped[str | None] = mapped_column(String(120))
    dine_option: Mapped[str | None] = mapped_column(String(10))  # counter orders: "here" | "to_go"
    customer_phone: Mapped[str | None] = mapped_column(String(40))
    guest_count: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text)

    discount_type: Mapped[DiscountType | None] = mapped_column(str_enum(DiscountType))
    discount_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    discount_reason: Mapped[str | None] = mapped_column(String(200))

    subtotal_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    discount_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    tax_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    total_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    # Maintained by the payment module from succeeded payments (never set directly).
    paid_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # applied to the bill, excluding tips
    tip_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    refunded_cents: Mapped[int] = mapped_column(BigInteger, default=0)

    # Kitchen progress (Phase 3), maintained by the kitchen module from its tickets.
    fulfillment_status: Mapped[FulfillmentStatus] = mapped_column(
        str_enum(FulfillmentStatus), default=FulfillmentStatus.NONE, server_default="none")
    is_rush: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    picked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Customer orders (Phase 4: online, phone and QR). Null on orders taken on the POS.
    online_state: Mapped[OnlineState | None] = mapped_column(str_enum(OnlineState))
    fulfillment_type: Mapped[FulfillmentType | None] = mapped_column(str_enum(FulfillmentType))
    customer_id: Mapped[uuid.UUID | None] = fk("customers.id", nullable=True, ondelete="SET NULL")
    customer_email: Mapped[str | None] = mapped_column(String(254))
    sms_updates: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # customer opted in
    payment_choice: Mapped[str | None] = mapped_column(String(20))  # online | in_store
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # None = as soon as possible
    promised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # ready / delivered by
    fire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # when it goes to the kitchen
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reject_reason: Mapped[str | None] = mapped_column(String(200))
    payment_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_address: Mapped[dict | None] = mapped_column(JSONB)
    delivery_fee_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    promo_code_id: Mapped[uuid.UUID | None] = fk("promo_codes.id", nullable=True, ondelete="SET NULL")
    # Phase 6: the order discount is the customer's loyalty reward
    loyalty_reward: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # SHA-256 of the customer's tracking link token (the token itself is only in the link).
    tracking_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    # offline sales: SHA-256 of the receipt code the tablet showed the customer as a QR code
    receipt_hash: Mapped[str | None] = mapped_column(String(64), unique=True)

    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(String(200))
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # Sold offline on a tablet and uploaded later (quick service part 3).
    offline_kit_id: Mapped[uuid.UUID | None] = fk("offline_kits.id", nullable=True, ondelete="SET NULL")
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_note: Mapped[str | None] = mapped_column(String(200))  # e.g. prices changed while offline
    truck_stop_id: Mapped[uuid.UUID | None] = fk("truck_stops.id", nullable=True, ondelete="SET NULL")  # part 2
    # Gift cards sold on this order (in subtotal and total, but not sales): reports take them out.
    gift_card_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")

    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="OrderItem.created_at", lazy="selectin"
    )
    taxes: Mapped[list["OrderTax"]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    __mapper_args__ = {"version_id_col": version}

    @property
    def balance_due_cents(self) -> int:
        return (self.total_cents or 0) - (self.paid_cents or 0)


class OrderItem(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "order_items"
    __table_args__ = (CheckConstraint("quantity > 0", name="qty_pos"),)
    order_id: Mapped[uuid.UUID] = fk("orders.id", ondelete="CASCADE")
    product_id: Mapped[uuid.UUID | None] = fk("products.id", nullable=True, ondelete="SET NULL")
    variant_id: Mapped[uuid.UUID | None] = fk("product_variants.id", nullable=True, ondelete="SET NULL")
    tax_category_id: Mapped[uuid.UUID] = fk("tax_categories.id", ondelete="RESTRICT")
    # Snapshots: an order must keep what was sold even if the menu changes later.
    name: Mapped[str] = mapped_column(String(160))
    variant_name: Mapped[str | None] = mapped_column(String(80))
    unit_price_cents: Mapped[int] = mapped_column(BigInteger)  # base/variant price
    modifiers_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # per unit
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    line_total_cents: Mapped[int] = mapped_column(BigInteger)
    notes: Mapped[str | None] = mapped_column(String(300))
    seat: Mapped[int | None] = mapped_column(Integer)
    course: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[OrderItemStatus] = mapped_column(str_enum(OrderItemStatus), default=OrderItemStatus.PENDING)
    added_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    void_reason: Mapped[str | None] = mapped_column(String(200))
    void_code: Mapped[VoidCode | None] = mapped_column(str_enum(VoidCode))  # Phase 7b: order accuracy
    # Catering package lines (Phase 5): the package billed, and what the kitchen makes for it
    # ([{"product_id", "name", "quantity"}], quantities already multiplied out).
    catering_package_id: Mapped[uuid.UUID | None] = fk("catering_packages.id", nullable=True, ondelete="SET NULL")
    components: Mapped[list | None] = mapped_column(JSONB)
    # A gift card sold on this line (cafés): not a sale, not taxed, not discounted, never sent to the kitchen.
    gift_card_id: Mapped[uuid.UUID | None] = fk("gift_cards.id", nullable=True, ondelete="SET NULL", index=False)

    order: Mapped[Order] = relationship(back_populates="items")
    modifiers: Mapped[list["OrderItemModifier"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class ItemRemake(UUIDPk, TenantScoped, Base):
    """An item made again after it was sent (Phase 7b). The bill does not change; the kitchen gets a new ticket and
    the recipe comes out of stock again. Append-only: the app role cannot update or delete rows."""
    __tablename__ = "item_remakes"
    __table_args__ = (Index("ix_item_remakes_location_created", "location_id", "created_at"),)

    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE", index=False)
    order_id: Mapped[uuid.UUID] = fk("orders.id", ondelete="CASCADE")
    order_item_id: Mapped[uuid.UUID] = fk("order_items.id", ondelete="CASCADE")
    product_id: Mapped[uuid.UUID | None] = fk("products.id", nullable=True, ondelete="SET NULL", index=False)
    name: Mapped[str] = mapped_column(String(160))
    quantity: Mapped[int] = mapped_column(Integer)
    code: Mapped[VoidCode] = mapped_column(str_enum(VoidCode))
    note: Mapped[str | None] = mapped_column(String(200))
    employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL", index=False)
    approved_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                           index=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OrderItemModifier(UUIDPk, TenantScoped, Base):
    __tablename__ = "order_item_modifiers"
    order_item_id: Mapped[uuid.UUID] = fk("order_items.id", ondelete="CASCADE")
    modifier_id: Mapped[uuid.UUID | None] = fk("modifiers.id", nullable=True, ondelete="SET NULL")
    group_name: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(String(120))
    price_delta_cents: Mapped[int] = mapped_column(BigInteger, default=0)


class OrderTax(UUIDPk, TenantScoped, Base):
    __tablename__ = "order_taxes"
    order_id: Mapped[uuid.UUID] = fk("orders.id", ondelete="CASCADE")
    tax_rate_id: Mapped[uuid.UUID | None] = fk("tax_rates.id", nullable=True, ondelete="SET NULL")
    name: Mapped[str] = mapped_column(String(40))
    rate_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    taxable_cents: Mapped[int] = mapped_column(BigInteger)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
