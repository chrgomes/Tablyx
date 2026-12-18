import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import Field, StringConstraints

from app.core.schemas import Cents, Name, Out, Schema
from app.models.enums import MovementKind, PurchaseOrderStatus, StockUnit

Qty = Annotated[Decimal, Field(gt=0, le=Decimal("1000000"), decimal_places=4)]
SignedQty = Annotated[Decimal, Field(ge=Decimal("-1000000"), le=Decimal("1000000"), decimal_places=4)]
NonNegQty = Annotated[Decimal, Field(ge=0, le=Decimal("1000000"), decimal_places=4)]
Reason = Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]
Text40 = Annotated[str, StringConstraints(max_length=60, strip_whitespace=True)]


class InventoryItemIn(Schema):
    name: Name
    sku: Text40 | None = None
    category: Text40 | None = None
    unit: StockUnit
    purchase_unit: Annotated[str, StringConstraints(max_length=30)] | None = None
    units_per_purchase: Qty = Decimal(1)
    cost_cents: Annotated[Decimal, Field(ge=0, le=Decimal("10000000"), decimal_places=4)] = Decimal(0)
    default_supplier_id: uuid.UUID | None = None
    is_active: bool = True


class StockLevelIn(Schema):
    reorder_point: NonNegQty | None = None
    par_level: NonNegQty | None = None


class InventoryItemOut(Out):
    name: str
    sku: str | None
    category: str | None
    unit: StockUnit
    purchase_unit: str | None
    units_per_purchase: Decimal
    cost_cents: Decimal
    default_supplier_id: uuid.UUID | None
    is_active: bool
    # at the requested location
    on_hand: Decimal = Decimal(0)
    reorder_point: Decimal | None = None
    par_level: Decimal | None = None
    low: bool = False
    value_cents: int = 0
    last_counted_at: datetime | None = None


class MovementOut(Out):
    location_id: uuid.UUID
    item_id: uuid.UUID
    item_name: str | None = None
    unit: StockUnit | None = None
    kind: MovementKind
    quantity: Decimal
    unit_cost_cents: Decimal
    value_cents: int
    on_hand_after: Decimal
    reason: str | None
    order_id: uuid.UUID | None
    order_number: int | None = None
    purchase_order_id: uuid.UUID | None
    employee_id: uuid.UUID | None
    employee_name: str | None = None
    created_at: datetime


class AdjustIn(Schema):
    location_id: uuid.UUID
    item_id: uuid.UUID
    quantity: SignedQty  # in the item's unit
    reason: Reason


class WasteLine(Schema):
    item_id: uuid.UUID
    quantity: Qty
    unit: StockUnit | None = None  # default: the item's unit


class WasteIn(Schema):
    location_id: uuid.UUID
    lines: list[WasteLine] = Field(min_length=1, max_length=200)
    reason: Reason


class CountLine(Schema):
    item_id: uuid.UUID
    counted: NonNegQty


class CountIn(Schema):
    location_id: uuid.UUID
    lines: list[CountLine] = Field(min_length=1, max_length=1000)
    note: Annotated[str, StringConstraints(max_length=200)] | None = None


class ReceiveIn(Schema):
    location_id: uuid.UUID
    item_id: uuid.UUID
    quantity: Qty  # stock units
    unit_cost_cents: Annotated[Decimal, Field(ge=0, le=Decimal("10000000"), decimal_places=4)]  # per stock unit
    reason: Annotated[str, StringConstraints(max_length=200)] | None = None


class RecipeLineIn(Schema):
    item_id: uuid.UUID
    variant_id: uuid.UUID | None = None
    quantity: Qty
    unit: StockUnit


class RecipeIn(Schema):
    lines: list[RecipeLineIn] = Field(max_length=100)


class RecipeLineOut(Out):
    item_id: uuid.UUID
    item_name: str
    variant_id: uuid.UUID | None
    quantity: Decimal
    unit: StockUnit
    cost_cents: Decimal


class RecipeOut(Schema):
    product_id: uuid.UUID | None = None
    modifier_id: uuid.UUID | None = None
    lines: list[RecipeLineOut]
    cost_cents: int  # general lines (no variant)


class ProductCostOut(Schema):
    product_id: uuid.UUID
    variant_id: uuid.UUID | None
    name: str
    variant_name: str | None
    price_cents: int
    cost_cents: int
    food_cost_percent: float | None
    has_recipe: bool


class FoodCostSummaryOut(Schema):
    net_sales_cents: int
    usage_cents: int
    waste_cents: int
    received_cents: int
    adjustment_cents: int
    count_variance_cents: int
    food_cost_percent: float | None  # usage (theoretical) / net sales
    actual_food_cost_percent: float | None  # usage + waste − count variance (gains reduce it) / net sales


class ValuationRow(Schema):
    category: str | None
    items: int
    value_cents: int


class ValuationOut(Schema):
    location_id: uuid.UUID
    total_cents: int
    by_category: list[ValuationRow]


class SupplierIn(Schema):
    name: Name
    contact_name: Annotated[str, StringConstraints(max_length=120)] | None = None
    email: Annotated[str, StringConstraints(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")] | None = None
    phone: Annotated[str, StringConstraints(max_length=40)] | None = None
    address: Annotated[str, StringConstraints(max_length=300)] | None = None
    account_number: Annotated[str, StringConstraints(max_length=60)] | None = None
    lead_days: Annotated[int, Field(ge=0, le=90)] | None = None
    notes: Annotated[str, StringConstraints(max_length=2000)] | None = None
    is_active: bool = True


class SupplierOut(Out):
    name: str
    contact_name: str | None
    email: str | None
    phone: str | None
    address: str | None
    account_number: str | None
    lead_days: int | None
    notes: str | None
    is_active: bool


class POLineIn(Schema):
    item_id: uuid.UUID
    quantity: Qty  # purchase units
    unit_cost_cents: Cents  # per purchase unit


class POIn(Schema):
    location_id: uuid.UUID
    supplier_id: uuid.UUID
    expected_on: datetime | None = None
    notes: Annotated[str, StringConstraints(max_length=2000)] | None = None
    lines: list[POLineIn] = Field(max_length=200)


class POPatch(Schema):
    expected_on: datetime | None = None
    notes: Annotated[str, StringConstraints(max_length=2000)] | None = None
    lines: list[POLineIn] | None = Field(default=None, max_length=200)


class POLineOut(Out):
    item_id: uuid.UUID
    item_name: str = ""
    purchase_unit: str | None = None
    unit: StockUnit | None = None
    units_per_purchase: Decimal = Decimal(1)
    quantity: Decimal
    unit_cost_cents: int
    received_quantity: Decimal
    line_total_cents: int = 0


class POOut(Out):
    location_id: uuid.UUID
    supplier_id: uuid.UUID
    supplier_name: str = ""
    number: int
    status: PurchaseOrderStatus
    expected_on: datetime | None
    notes: str | None
    sent_at: datetime | None
    received_at: datetime | None
    created_at: datetime
    total_cents: int = 0
    lines: list[POLineOut] = []


class ReceiveLineIn(Schema):
    line_id: uuid.UUID
    quantity: NonNegQty  # purchase units received now
    unit_cost_cents: Cents | None = None  # invoice price, if different


class POReceiveIn(Schema):
    lines: list[ReceiveLineIn] = Field(min_length=1, max_length=200)
    close: bool = False  # nothing more is coming: mark received even if short


class SuggestLineOut(Schema):
    item_id: uuid.UUID
    item_name: str
    on_hand: Decimal
    par_level: Decimal | None
    reorder_point: Decimal | None
    quantity: Decimal  # purchase units to order
    unit_cost_cents: int
