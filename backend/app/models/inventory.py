"""Inventory and food cost (Phase 6).

An inventory item is an ingredient or a stocked good, counted in one stock unit. Stock is kept per location.
Recipes link menu products (optionally one variant) and modifiers to the inventory they use; when an item is
sent to the kitchen, its recipe quantities are deducted as ``sale`` movements. Every change to stock is a row
in ``stock_movements`` (append-only), so the stock history and valuation can always be explained."""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TenantScoped, Timestamps, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import MovementKind, PurchaseOrderStatus, StockUnit

QTY = Numeric(14, 4)
COST = Numeric(14, 4)  # cents per stock unit (fractional: a gram of cheese costs 1.35 cents)


class InventoryItem(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "inventory_items"
    __table_args__ = (CheckConstraint("units_per_purchase > 0", name="units_per_purchase_positive"),)
    name: Mapped[str] = mapped_column(String(120))
    sku: Mapped[str | None] = mapped_column(String(60))
    category: Mapped[str | None] = mapped_column(String(60))  # produce, dairy, dry goods, packaging…
    unit: Mapped[StockUnit] = mapped_column(str_enum(StockUnit))  # the unit stock is counted in
    # How the supplier sells it: e.g. a case (purchase unit) of 24 each, a 10 kg bag = 10 (kg).
    purchase_unit: Mapped[str | None] = mapped_column(String(30))
    units_per_purchase: Mapped[Decimal] = mapped_column(QTY, default=Decimal(1))
    cost_cents: Mapped[Decimal] = mapped_column(COST, default=Decimal(0))  # per stock unit, weighted average
    default_supplier_id: Mapped[uuid.UUID | None] = fk("suppliers.id", nullable=True, ondelete="SET NULL")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    stock: Mapped[list["InventoryStock"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class InventoryStock(TenantScoped, Base):
    """An item's stock at one location. ``on_hand`` may go negative (sales are never blocked by stock)."""

    __tablename__ = "inventory_stock"
    item_id: Mapped[uuid.UUID] = pk_fk("inventory_items.id")
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    on_hand: Mapped[Decimal] = mapped_column(QTY, default=Decimal(0))
    reorder_point: Mapped[Decimal | None] = mapped_column(QTY)  # low-stock alert at or below this
    par_level: Mapped[Decimal | None] = mapped_column(QTY)  # order up to this
    last_counted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    low_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # when it fell to the reorder point


class RecipeLine(UUIDPk, Timestamps, TenantScoped, Base):
    """One ingredient of a product (all its variants, or one variant) or of a modifier (an add-on)."""

    __tablename__ = "recipe_lines"
    __table_args__ = (
        CheckConstraint("(product_id IS NULL) <> (modifier_id IS NULL)", name="product_or_modifier"),
        CheckConstraint("variant_id IS NULL OR product_id IS NOT NULL", name="variant_needs_product"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
    )
    product_id: Mapped[uuid.UUID | None] = fk("products.id", nullable=True, ondelete="CASCADE")
    variant_id: Mapped[uuid.UUID | None] = fk("product_variants.id", nullable=True, ondelete="CASCADE")
    modifier_id: Mapped[uuid.UUID | None] = fk("modifiers.id", nullable=True, ondelete="CASCADE")
    item_id: Mapped[uuid.UUID] = fk("inventory_items.id", ondelete="CASCADE")
    quantity: Mapped[Decimal] = mapped_column(QTY)
    unit: Mapped[StockUnit] = mapped_column(str_enum(StockUnit))  # converted to the item's unit


class StockMovement(UUIDPk, TenantScoped, Base):
    """Append-only stock ledger. ``quantity`` is signed, in the item's stock unit."""

    __tablename__ = "stock_movements"
    __table_args__ = (Index("ix_stock_movements_location_item_created", "location_id", "item_id", "created_at"),)
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE", index=False)
    item_id: Mapped[uuid.UUID] = fk("inventory_items.id", ondelete="CASCADE")
    kind: Mapped[MovementKind] = mapped_column(str_enum(MovementKind))
    quantity: Mapped[Decimal] = mapped_column(QTY)
    unit_cost_cents: Mapped[Decimal] = mapped_column(COST)  # cost per unit when it moved
    value_cents: Mapped[int] = mapped_column(BigInteger)  # signed: quantity × unit cost, rounded
    on_hand_after: Mapped[Decimal] = mapped_column(QTY)
    reason: Mapped[str | None] = mapped_column(String(200))
    order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True, ondelete="SET NULL")
    order_item_id: Mapped[uuid.UUID | None] = fk("order_items.id", nullable=True, ondelete="SET NULL")
    purchase_order_id: Mapped[uuid.UUID | None] = fk("purchase_orders.id", nullable=True, ondelete="SET NULL")
    reverses_id: Mapped[uuid.UUID | None] = fk("stock_movements.id", nullable=True, ondelete="SET NULL")
    employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL", index=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Supplier(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "suppliers"
    name: Mapped[str] = mapped_column(String(120))
    contact_name: Mapped[str | None] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(254))
    phone: Mapped[str | None] = mapped_column(String(40))
    address: Mapped[str | None] = mapped_column(String(300))
    account_number: Mapped[str | None] = mapped_column(String(60))  # the restaurant's account with the supplier
    lead_days: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class PurchaseOrder(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (UniqueConstraint("tenant_id", "number"),)
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="RESTRICT")
    supplier_id: Mapped[uuid.UUID] = fk("suppliers.id", ondelete="RESTRICT")
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[PurchaseOrderStatus] = mapped_column(str_enum(PurchaseOrderStatus),
                                                        default=PurchaseOrderStatus.DRAFT)
    expected_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lines: Mapped[list["PurchaseOrderLine"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="PurchaseOrderLine.position")


class PurchaseOrderLine(UUIDPk, TenantScoped, Base):
    """Quantities are in the item's purchase unit (cases, bags); costs are per purchase unit."""

    __tablename__ = "purchase_order_lines"
    purchase_order_id: Mapped[uuid.UUID] = fk("purchase_orders.id", ondelete="CASCADE")
    item_id: Mapped[uuid.UUID] = fk("inventory_items.id", ondelete="RESTRICT")
    position: Mapped[int] = mapped_column(Integer, default=0)
    quantity: Mapped[Decimal] = mapped_column(QTY)
    unit_cost_cents: Mapped[int] = mapped_column(BigInteger)
    received_quantity: Mapped[Decimal] = mapped_column(QTY, default=Decimal(0))
