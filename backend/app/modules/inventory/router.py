"""Inventory and food cost API: items and stock per location, recipes, stock movements (history, adjustments,
waste, counts, receiving), suppliers, purchase orders, low-stock alerts, valuation and food cost."""
import math
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.core.audit import audit
from app.core.deps import Ctx, get_ctx, require, utcnow
from app.core.errors import AppError, Conflict, Forbidden
from app.core.permissions import P
from app.core.schemas import Page
from app.models import (
    Employee,
    InventoryItem,
    InventoryStock,
    Location,
    Modifier,
    Order,
    Product,
    ProductVariant,
    PurchaseOrder,
    PurchaseOrderLine,
    RecipeLine,
    StockMovement,
    Supplier,
)
from app.models.enums import MovementKind, OrderStatus, PurchaseOrderStatus
from app.modules.common import apply_patch, get_or_404
from app.modules.inventory import service as svc
from app.modules.inventory.schemas import (
    AdjustIn,
    CountIn,
    FoodCostSummaryOut,
    InventoryItemIn,
    InventoryItemOut,
    MovementOut,
    POIn,
    POLineOut,
    POOut,
    POPatch,
    POReceiveIn,
    ProductCostOut,
    ReceiveIn,
    RecipeIn,
    RecipeLineOut,
    RecipeOut,
    StockLevelIn,
    SuggestLineOut,
    SupplierIn,
    SupplierOut,
    ValuationOut,
    ValuationRow,
    WasteIn,
)
from app.modules.kitchen.realtime import notify as live

router = APIRouter(prefix="/inventory", tags=["inventory"])
manage = require(P.INVENTORY_MANAGE)


def counter(ctx: Ctx = Depends(get_ctx)) -> Ctx:
    """Counts, waste and deliveries: inventory managers, or staff allowed to count."""
    p = ctx.principal
    if not (p.has(P.INVENTORY_MANAGE) or p.has(P.INVENTORY_COUNT)):
        raise Forbidden("Missing permission: inventory.count", code="permission_denied",
                        details={"permission": P.INVENTORY_COUNT})
    return ctx


def _location(ctx: Ctx, location_id: uuid.UUID) -> Location:
    ctx.principal.require_location(location_id)
    return get_or_404(ctx.db, Location, location_id, "Location")


def _item(ctx: Ctx, item_id: uuid.UUID) -> InventoryItem:
    return get_or_404(ctx.db, InventoryItem, item_id, "Inventory item")


def _item_out(item: InventoryItem, location_id: uuid.UUID | None) -> InventoryItemOut:
    out = InventoryItemOut.model_validate(item)
    if location_id is None:
        on_hand = sum((s.on_hand for s in item.stock), Decimal(0))
        return out.model_copy(update={"on_hand": on_hand, "value_cents": svc.cents(max(on_hand, 0) * item.cost_cents),
                                      "low": any(svc.is_low(s) for s in item.stock)})
    s = next((s for s in item.stock if s.location_id == location_id), None)
    if s is None:
        return out
    return out.model_copy(update={
        "on_hand": s.on_hand, "reorder_point": s.reorder_point, "par_level": s.par_level, "low": svc.is_low(s),
        "value_cents": svc.cents(max(s.on_hand, 0) * item.cost_cents), "last_counted_at": s.last_counted_at})


# ======================= items and stock =======================
@router.get("/items", response_model=list[InventoryItemOut])
def list_items(location_id: uuid.UUID | None = None, include_inactive: bool = False, low_only: bool = False,
               ctx: Ctx = Depends(counter)):
    if location_id:
        _location(ctx, location_id)
    elif not ctx.principal.all_locations:
        raise AppError("Choose a location", code="location_required")
    q = select(InventoryItem)
    if not include_inactive:
        q = q.where(InventoryItem.is_active.is_(True))
    out = [_item_out(i, location_id) for i in ctx.db.scalars(q.order_by(InventoryItem.category, InventoryItem.name))]
    return [o for o in out if o.low] if low_only else out


def _check_supplier(ctx: Ctx, supplier_id: uuid.UUID | None) -> None:
    if supplier_id:
        get_or_404(ctx.db, Supplier, supplier_id, "Supplier")


@router.post("/items", response_model=InventoryItemOut, status_code=201)
def create_item(body: InventoryItemIn, ctx: Ctx = Depends(manage)):
    _check_supplier(ctx, body.default_supplier_id)
    item = InventoryItem(**body.model_dump())
    ctx.db.add(item)
    ctx.db.flush()
    audit(ctx, "inventory.item_created", entity_type="inventory_item", entity_id=item.id, data={"name": item.name})
    ctx.db.commit()
    return _item_out(item, None)


@router.patch("/items/{item_id}", response_model=InventoryItemOut)
def update_item(item_id: uuid.UUID, body: InventoryItemIn, ctx: Ctx = Depends(manage)):
    item = _item(ctx, item_id)
    _check_supplier(ctx, body.default_supplier_id)
    if body.unit != item.unit:
        used = ctx.db.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.item_id == item.id))
        if used:
            raise Conflict("This item already has stock history; its unit cannot change", code="unit_locked")
        bad = ctx.db.scalars(select(RecipeLine).where(RecipeLine.item_id == item.id)).all()
        if any(not svc.compatible(ln.unit, body.unit) for ln in bad):
            raise Conflict("Recipes use this item in a unit that does not convert", code="unit_mismatch")
    changes = apply_patch(item, body.model_dump())
    if changes:
        audit(ctx, "inventory.item_updated", entity_type="inventory_item", entity_id=item.id, data=changes)
    ctx.db.commit()
    return _item_out(item, None)


@router.delete("/items/{item_id}", status_code=204)
def delete_item(item_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    """Items with stock history or on purchase orders are deactivated (the history stays); others are deleted."""
    item = _item(ctx, item_id)
    used = ctx.db.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.item_id == item.id)) or \
        ctx.db.scalar(select(func.count()).select_from(PurchaseOrderLine).where(PurchaseOrderLine.item_id == item.id))
    if used:
        item.is_active = False
        audit(ctx, "inventory.item_deactivated", entity_type="inventory_item", entity_id=item.id)
    else:
        audit(ctx, "inventory.item_deleted", entity_type="inventory_item", entity_id=item.id, data={"name": item.name})
        ctx.db.delete(item)
    ctx.db.commit()


@router.put("/items/{item_id}/levels/{location_id}", response_model=InventoryItemOut)
def set_levels(item_id: uuid.UUID, location_id: uuid.UUID, body: StockLevelIn, ctx: Ctx = Depends(manage)):
    _location(ctx, location_id)
    item = _item(ctx, item_id)
    row = svc.stock_row(ctx.db, item.id, location_id)
    row.reorder_point, row.par_level = body.reorder_point, body.par_level
    row.low_since = (row.low_since or utcnow()) if svc.is_low(row) else None
    ctx.db.commit()
    ctx.db.refresh(item)
    return _item_out(item, location_id)


# ======================= movements =======================
def _movements_out(ctx: Ctx, rows: list[StockMovement]) -> list[MovementOut]:
    items = {i.id: i for i in ctx.db.scalars(select(InventoryItem).where(
        InventoryItem.id.in_({m.item_id for m in rows})))} if rows else {}
    emp_ids = {m.employee_id for m in rows if m.employee_id}
    emps = {e.id: e for e in ctx.db.scalars(select(Employee).where(Employee.id.in_(emp_ids)))} if emp_ids else {}
    order_ids = {m.order_id for m in rows if m.order_id}
    numbers = dict(ctx.db.execute(select(Order.id, Order.order_number).where(Order.id.in_(order_ids))).all()) \
        if order_ids else {}
    out = []
    for m in rows:
        i, e = items.get(m.item_id), emps.get(m.employee_id)
        out.append(MovementOut.model_validate(m).model_copy(update={
            "item_name": i.name if i else None, "unit": i.unit if i else None,
            "employee_name": (e.display_name or f"{e.first_name} {e.last_name}".strip()) if e else None,
            "order_number": numbers.get(m.order_id)}))
    return out


@router.get("/movements", response_model=Page[MovementOut])
def list_movements(location_id: uuid.UUID, item_id: uuid.UUID | None = None,
                   kind: list[MovementKind] | None = Query(default=None), start: datetime | None = None,
                   end: datetime | None = None, limit: int = Query(default=100, ge=1, le=500),
                   offset: int = Query(default=0, ge=0), ctx: Ctx = Depends(counter)):
    _location(ctx, location_id)
    q = select(StockMovement).where(StockMovement.location_id == location_id)
    if item_id:
        q = q.where(StockMovement.item_id == item_id)
    if kind:
        q = q.where(StockMovement.kind.in_(kind))
    if start:
        q = q.where(StockMovement.created_at >= start)
    if end:
        q = q.where(StockMovement.created_at < end)
    total = ctx.db.scalar(select(func.count()).select_from(q.subquery()))
    rows = ctx.db.scalars(q.order_by(StockMovement.created_at.desc(), StockMovement.id).limit(limit).offset(offset))
    return Page(items=_movements_out(ctx, list(rows)), total=total)


def _done(ctx: Ctx, location_id: uuid.UUID, moved: list[svc.MoveResult]) -> list[MovementOut]:
    ctx.db.flush()
    live(ctx.db, location_id, "inventory")
    ctx.db.commit()
    return _movements_out(ctx, [r.movement for r in moved])


@router.post("/adjustments", response_model=list[MovementOut], status_code=201)
def adjust(body: AdjustIn, ctx: Ctx = Depends(manage)):
    _location(ctx, body.location_id)
    if body.quantity == 0:
        raise AppError("Enter a quantity to add or remove", code="invalid_quantity")
    item = _item(ctx, body.item_id)
    r = svc.move(ctx.db, item, body.location_id, MovementKind.ADJUSTMENT, body.quantity, reason=body.reason,
                 employee_id=ctx.principal.employee_id)
    audit(ctx, "inventory.adjusted", entity_type="inventory_item", entity_id=item.id, location_id=body.location_id,
          data={"quantity": str(body.quantity), "reason": body.reason})
    return _done(ctx, body.location_id, [r])


@router.post("/waste", response_model=list[MovementOut], status_code=201)
def record_waste(body: WasteIn, ctx: Ctx = Depends(counter)):
    _location(ctx, body.location_id)
    moved = []
    for ln in body.lines:
        item = _item(ctx, ln.item_id)
        qty = svc.convert(ln.quantity, ln.unit, item.unit) if ln.unit else ln.quantity
        moved.append(svc.move(ctx.db, item, body.location_id, MovementKind.WASTE, -qty, reason=body.reason,
                              employee_id=ctx.principal.employee_id))
    audit(ctx, "inventory.waste_recorded", location_id=body.location_id,
          data={"lines": len(body.lines), "reason": body.reason})
    return _done(ctx, body.location_id, moved)


@router.post("/counts", response_model=list[MovementOut], status_code=201)
def record_count(body: CountIn, ctx: Ctx = Depends(counter)):
    """A stock count: each counted quantity replaces the on-hand figure; the difference is recorded."""
    _location(ctx, body.location_id)
    moved, now, variance = [], utcnow(), 0
    for ln in body.lines:
        item = _item(ctx, ln.item_id)
        row = svc.stock_row(ctx.db, item.id, body.location_id)
        row.last_counted_at = now
        diff = Decimal(ln.counted) - row.on_hand
        if diff != 0:
            r = svc.move(ctx.db, item, body.location_id, MovementKind.COUNT, diff, reason=body.note or "Stock count",
                         employee_id=ctx.principal.employee_id)
            variance += r.movement.value_cents
            moved.append(r)
    audit(ctx, "inventory.counted", location_id=body.location_id,
          data={"lines": len(body.lines), "changed": len(moved), "variance_cents": variance})
    return _done(ctx, body.location_id, moved)


@router.post("/receive", response_model=list[MovementOut], status_code=201)
def receive_stock(body: ReceiveIn, ctx: Ctx = Depends(counter)):
    """A delivery without a purchase order."""
    _location(ctx, body.location_id)
    item = _item(ctx, body.item_id)
    m = svc.receive(ctx.db, item, body.location_id, body.quantity, body.unit_cost_cents,
                    reason=body.reason or "Received", employee_id=ctx.principal.employee_id)
    audit(ctx, "inventory.received", entity_type="inventory_item", entity_id=item.id, location_id=body.location_id,
          data={"quantity": str(body.quantity), "unit_cost_cents": str(body.unit_cost_cents)})
    return _done(ctx, body.location_id, [svc.MoveResult(m, False)])


# ======================= recipes and food cost =======================
def _recipe_out(ctx: Ctx, lines: list[RecipeLine], **key) -> RecipeOut:
    items = {i.id: i for i in ctx.db.scalars(select(InventoryItem).where(
        InventoryItem.id.in_({ln.item_id for ln in lines})))} if lines else {}
    out = []
    for ln in lines:
        i = items[ln.item_id]
        cost = (svc.convert(ln.quantity, ln.unit, i.unit) * i.cost_cents).quantize(svc.Q4)
        out.append(RecipeLineOut(id=ln.id, item_id=ln.item_id, item_name=i.name, variant_id=ln.variant_id,
                                 quantity=ln.quantity, unit=ln.unit, cost_cents=cost))
    general = [ln for ln in lines if ln.variant_id is None]
    return RecipeOut(lines=out, cost_cents=svc.cents(svc.recipe_cost(ctx.db, general)), **key)


def _validate_lines(ctx: Ctx, body: RecipeIn, product: Product | None) -> None:
    variants = {v.id for v in ctx.db.scalars(select(ProductVariant).where(
        ProductVariant.product_id == product.id))} if product else set()
    seen = set()
    for ln in body.lines:
        item = _item(ctx, ln.item_id)
        if not svc.compatible(item.unit, ln.unit):
            raise AppError(f"{item.name} is counted in {item.unit.value}; {ln.unit.value} does not convert",
                           code="unit_mismatch")
        if ln.variant_id is not None and ln.variant_id not in variants:
            raise AppError("That size/variant is not part of this product", code="invalid_variant")
        key = (ln.item_id, ln.variant_id)
        if key in seen:
            raise AppError(f"{item.name} is listed twice", code="duplicate_ingredient")
        seen.add(key)


@router.get("/recipes/products/{product_id}", response_model=RecipeOut)
def get_product_recipe(product_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    get_or_404(ctx.db, Product, product_id, "Product")
    lines = ctx.db.scalars(select(RecipeLine).where(RecipeLine.product_id == product_id)
                           .order_by(RecipeLine.created_at)).all()
    return _recipe_out(ctx, list(lines), product_id=product_id)


@router.put("/recipes/products/{product_id}", response_model=RecipeOut)
def set_product_recipe(product_id: uuid.UUID, body: RecipeIn, ctx: Ctx = Depends(manage)):
    product = get_or_404(ctx.db, Product, product_id, "Product")
    _validate_lines(ctx, body, product)
    for ln in ctx.db.scalars(select(RecipeLine).where(RecipeLine.product_id == product_id)):
        ctx.db.delete(ln)
    ctx.db.flush()
    for ln in body.lines:
        ctx.db.add(RecipeLine(product_id=product_id, **ln.model_dump()))
    audit(ctx, "inventory.recipe_updated", entity_type="product", entity_id=product_id,
          data={"lines": len(body.lines)})
    ctx.db.commit()
    return get_product_recipe(product_id, ctx)


@router.get("/recipes/modifiers/{modifier_id}", response_model=RecipeOut)
def get_modifier_recipe(modifier_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    get_or_404(ctx.db, Modifier, modifier_id, "Modifier")
    lines = ctx.db.scalars(select(RecipeLine).where(RecipeLine.modifier_id == modifier_id)
                           .order_by(RecipeLine.created_at)).all()
    return _recipe_out(ctx, list(lines), modifier_id=modifier_id)


@router.put("/recipes/modifiers/{modifier_id}", response_model=RecipeOut)
def set_modifier_recipe(modifier_id: uuid.UUID, body: RecipeIn, ctx: Ctx = Depends(manage)):
    get_or_404(ctx.db, Modifier, modifier_id, "Modifier")
    if any(ln.variant_id for ln in body.lines):
        raise AppError("Modifier recipes have no variants", code="invalid_variant")
    _validate_lines(ctx, body, None)
    for ln in ctx.db.scalars(select(RecipeLine).where(RecipeLine.modifier_id == modifier_id)):
        ctx.db.delete(ln)
    ctx.db.flush()
    for ln in body.lines:
        ctx.db.add(RecipeLine(modifier_id=modifier_id, **ln.model_dump(exclude={"variant_id"})))
    audit(ctx, "inventory.recipe_updated", entity_type="modifier", entity_id=modifier_id,
          data={"lines": len(body.lines)})
    ctx.db.commit()
    return get_modifier_recipe(modifier_id, ctx)


@router.get("/food-cost/products", response_model=list[ProductCostOut])
def food_cost_products(restaurant_id: uuid.UUID | None = None, ctx: Ctx = Depends(manage)):
    return svc.product_costs(ctx.db, restaurant_id)


@router.get("/food-cost/summary", response_model=FoodCostSummaryOut)
def food_cost_summary(location_id: uuid.UUID, start_day: date | None = None, end_day: date | None = None,
                      start: datetime | None = None, end: datetime | None = None, ctx: Ctx = Depends(manage)):
    """Food cost over business days ``start_day``..``end_day`` (inclusive; Phase 7b: sales count on the business day
    they closed in, as in the analytics reports), or over an exact ``start``/``end`` time range."""
    loc = _location(ctx, location_id)
    if start_day and end_day:
        from app.modules.analytics.business_day import Hours

        if end_day < start_day or (end_day - start_day).days > 366:
            raise AppError("Choose a period of up to a year", code="invalid_period")
        start, end = Hours.of(loc).bounds(start_day, end_day)
    elif start is None or end is None:
        raise AppError("Choose a period", code="invalid_period")
    if end <= start or end - start > timedelta(days=367):
        raise AppError("Choose a period of up to a year", code="invalid_period")
    u = svc.usage_summary(ctx.db, location_id, start, end)
    net = ctx.db.scalar(select(func.coalesce(func.sum(Order.subtotal_cents - Order.discount_cents), 0)).where(
        Order.location_id == location_id, Order.status == OrderStatus.CLOSED,
        Order.closed_at >= start, Order.closed_at < end)) or 0
    actual = u["usage_cents"] + u["waste_cents"] - u["count_variance_cents"] - u["adjustment_cents"]
    pct = (lambda v: round(v / net * 100, 1) if net else None)
    return FoodCostSummaryOut(net_sales_cents=int(net), **u, food_cost_percent=pct(u["usage_cents"]),
                              actual_food_cost_percent=pct(actual))


@router.get("/valuation", response_model=ValuationOut)
def valuation(location_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    """What the stock on hand is worth (on hand × current average cost; negative stock counts as zero)."""
    _location(ctx, location_id)
    rows = ctx.db.execute(select(InventoryItem.category, InventoryStock.on_hand, InventoryItem.cost_cents).join(
        InventoryStock, InventoryStock.item_id == InventoryItem.id).where(
        InventoryStock.location_id == location_id, InventoryItem.is_active.is_(True))).all()
    cats: dict[str | None, list[int]] = {}
    for cat, on_hand, cost in rows:
        acc = cats.setdefault(cat, [0, 0])
        acc[0] += 1
        acc[1] += svc.cents(max(on_hand, 0) * cost)
    by = [ValuationRow(category=c, items=n, value_cents=v)
          for c, (n, v) in sorted(cats.items(), key=lambda x: x[0] or "")]
    return ValuationOut(location_id=location_id, total_cents=sum(r.value_cents for r in by), by_category=by)


# ======================= suppliers =======================
@router.get("/suppliers", response_model=list[SupplierOut])
def list_suppliers(ctx: Ctx = Depends(counter)):
    return ctx.db.scalars(select(Supplier).order_by(Supplier.name)).all()


@router.post("/suppliers", response_model=SupplierOut, status_code=201)
def create_supplier(body: SupplierIn, ctx: Ctx = Depends(manage)):
    s = Supplier(**body.model_dump())
    ctx.db.add(s)
    ctx.db.flush()
    audit(ctx, "inventory.supplier_created", entity_type="supplier", entity_id=s.id, data={"name": s.name})
    ctx.db.commit()
    return s


@router.patch("/suppliers/{supplier_id}", response_model=SupplierOut)
def update_supplier(supplier_id: uuid.UUID, body: SupplierIn, ctx: Ctx = Depends(manage)):
    s = get_or_404(ctx.db, Supplier, supplier_id, "Supplier")
    changes = apply_patch(s, body.model_dump())
    if changes:
        audit(ctx, "inventory.supplier_updated", entity_type="supplier", entity_id=s.id, data=changes)
    ctx.db.commit()
    return s


@router.delete("/suppliers/{supplier_id}", status_code=204)
def delete_supplier(supplier_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    s = get_or_404(ctx.db, Supplier, supplier_id, "Supplier")
    if ctx.db.scalar(select(func.count()).select_from(PurchaseOrder).where(PurchaseOrder.supplier_id == s.id)):
        s.is_active = False
    else:
        ctx.db.delete(s)
    audit(ctx, "inventory.supplier_removed", entity_type="supplier", entity_id=supplier_id)
    ctx.db.commit()


# ======================= purchase orders =======================
def _po_out(ctx: Ctx, po: PurchaseOrder) -> POOut:
    items = {i.id: i for i in ctx.db.scalars(select(InventoryItem).where(
        InventoryItem.id.in_({ln.item_id for ln in po.lines})))} if po.lines else {}
    lines = []
    for ln in po.lines:
        i = items.get(ln.item_id)
        lines.append(POLineOut.model_validate(ln).model_copy(update={
            "item_name": i.name if i else "", "purchase_unit": i.purchase_unit if i else None,
            "unit": i.unit if i else None, "units_per_purchase": i.units_per_purchase if i else Decimal(1),
            "line_total_cents": svc.cents(ln.quantity * ln.unit_cost_cents)}))
    supplier = ctx.db.get(Supplier, po.supplier_id)
    return POOut.model_validate(po).model_copy(update={
        "lines": lines, "supplier_name": supplier.name if supplier else "",
        "total_cents": sum(x.line_total_cents for x in lines)})


def _po(ctx: Ctx, po_id: uuid.UUID, *, lock: bool = False) -> PurchaseOrder:
    q = select(PurchaseOrder).where(PurchaseOrder.id == po_id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    po = ctx.db.scalar(q)
    if po is None or not ctx.principal.can_access_location(po.location_id):
        from app.core.errors import NotFound

        raise NotFound("Purchase order not found")
    return po


def _set_lines(ctx: Ctx, po: PurchaseOrder, lines) -> None:  # noqa: ANN001
    seen = set()
    for ln in lines:
        _item(ctx, ln.item_id)
        if ln.item_id in seen:
            raise AppError("An item is listed twice", code="duplicate_item")
        seen.add(ln.item_id)
    po.lines = [PurchaseOrderLine(item_id=ln.item_id, quantity=ln.quantity, unit_cost_cents=ln.unit_cost_cents,
                                  position=n) for n, ln in enumerate(lines)]


@router.get("/purchase-orders", response_model=list[POOut])
def list_pos(location_id: uuid.UUID, status: list[PurchaseOrderStatus] | None = Query(default=None),
             limit: int = Query(default=100, ge=1, le=500), ctx: Ctx = Depends(counter)):
    _location(ctx, location_id)
    q = select(PurchaseOrder).where(PurchaseOrder.location_id == location_id)
    if status:
        q = q.where(PurchaseOrder.status.in_(status))
    return [_po_out(ctx, po) for po in ctx.db.scalars(q.order_by(PurchaseOrder.number.desc()).limit(limit))]


@router.get("/purchase-orders/suggest", response_model=list[SuggestLineOut])
def suggest_po(location_id: uuid.UUID, supplier_id: uuid.UUID | None = None, ctx: Ctx = Depends(manage)):
    """Items at or below their reorder point: order enough (whole purchase units) to reach par."""
    _location(ctx, location_id)
    q = select(InventoryItem, InventoryStock).join(InventoryStock, InventoryStock.item_id == InventoryItem.id).where(
        InventoryStock.location_id == location_id, InventoryItem.is_active.is_(True))
    if supplier_id:
        q = q.where(InventoryItem.default_supplier_id == supplier_id)
    out = []
    for item, s in ctx.db.execute(q.order_by(InventoryItem.name)).all():
        if not svc.is_low(s):
            continue
        target = s.par_level if s.par_level is not None else s.reorder_point * 2
        need = max(target - s.on_hand, Decimal(0))
        units = Decimal(math.ceil(need / item.units_per_purchase)) if need > 0 else Decimal(1)
        out.append(SuggestLineOut(item_id=item.id, item_name=item.name, on_hand=s.on_hand, par_level=s.par_level,
                                  reorder_point=s.reorder_point, quantity=units,
                                  unit_cost_cents=svc.cents(item.cost_cents * item.units_per_purchase)))
    return out


@router.post("/purchase-orders", response_model=POOut, status_code=201)
def create_po(body: POIn, ctx: Ctx = Depends(manage)):
    _location(ctx, body.location_id)
    get_or_404(ctx.db, Supplier, body.supplier_id, "Supplier")
    ctx.db.execute(select(func.pg_advisory_xact_lock(func.hashtext("po_number:" + str(ctx.tenant_id)))))
    number = (ctx.db.scalar(select(func.max(PurchaseOrder.number))) or 1000) + 1
    po = PurchaseOrder(location_id=body.location_id, supplier_id=body.supplier_id, number=number,
                       expected_on=body.expected_on, notes=body.notes, created_by_employee_id=ctx.principal.employee_id)
    _set_lines(ctx, po, body.lines)
    ctx.db.add(po)
    ctx.db.flush()
    audit(ctx, "inventory.po_created", entity_type="purchase_order", entity_id=po.id, location_id=po.location_id,
          data={"number": number})
    ctx.db.commit()
    return _po_out(ctx, po)


@router.get("/purchase-orders/{po_id}", response_model=POOut)
def get_po(po_id: uuid.UUID, ctx: Ctx = Depends(counter)):
    return _po_out(ctx, _po(ctx, po_id))


@router.patch("/purchase-orders/{po_id}", response_model=POOut)
def update_po(po_id: uuid.UUID, body: POPatch, ctx: Ctx = Depends(manage)):
    po = _po(ctx, po_id, lock=True)
    if po.status not in (PurchaseOrderStatus.DRAFT, PurchaseOrderStatus.SENT):
        raise Conflict("Only draft or sent purchase orders can be edited", code="po_locked")
    fields = body.model_dump(exclude_unset=True)
    if "lines" in fields and body.lines is not None:
        if po.status != PurchaseOrderStatus.DRAFT:
            raise Conflict("Lines can only change while the order is a draft", code="po_locked")
        _set_lines(ctx, po, body.lines)
    for k in ("expected_on", "notes"):
        if k in fields:
            setattr(po, k, fields[k])
    ctx.db.commit()
    return _po_out(ctx, po)


@router.post("/purchase-orders/{po_id}/send", response_model=POOut)
def send_po(po_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    """Mark the order as placed with the supplier (send it by email or phone; the PO view is printable)."""
    po = _po(ctx, po_id, lock=True)
    if po.status != PurchaseOrderStatus.DRAFT:
        raise Conflict("Only a draft can be sent", code="po_not_draft")
    if not po.lines:
        raise AppError("Add at least one line", code="po_empty")
    po.status, po.sent_at = PurchaseOrderStatus.SENT, utcnow()
    audit(ctx, "inventory.po_sent", entity_type="purchase_order", entity_id=po.id, location_id=po.location_id)
    ctx.db.commit()
    return _po_out(ctx, po)


@router.post("/purchase-orders/{po_id}/receive", response_model=POOut)
def receive_po(po_id: uuid.UUID, body: POReceiveIn, ctx: Ctx = Depends(counter)):
    """Receive a delivery against the order (all of it or part); stock and average cost update."""
    po = _po(ctx, po_id, lock=True)
    if po.status not in (PurchaseOrderStatus.SENT, PurchaseOrderStatus.PARTIAL):
        raise Conflict("Send the purchase order before receiving it", code="po_not_open")
    lines = {ln.id: ln for ln in po.lines}
    received = 0
    for r in body.lines:
        ln = lines.get(r.line_id)
        if ln is None:
            raise AppError("That line is not on this purchase order", code="invalid_line")
        if r.quantity == 0:
            continue
        item = _item(ctx, ln.item_id)
        if r.unit_cost_cents is not None:
            ln.unit_cost_cents = r.unit_cost_cents
        stock_qty = Decimal(r.quantity) * item.units_per_purchase
        svc.receive(ctx.db, item, po.location_id, stock_qty, Decimal(ln.unit_cost_cents) / item.units_per_purchase,
                    purchase_order_id=po.id, reason=f"PO {po.number}", employee_id=ctx.principal.employee_id)
        ln.received_quantity = ln.received_quantity + Decimal(r.quantity)
        received += 1
    complete = all(ln.received_quantity >= ln.quantity for ln in po.lines)
    if complete or body.close:
        po.status, po.received_at = PurchaseOrderStatus.RECEIVED, utcnow()
    elif received:
        po.status = PurchaseOrderStatus.PARTIAL
    audit(ctx, "inventory.po_received", entity_type="purchase_order", entity_id=po.id, location_id=po.location_id,
          data={"lines": received, "status": po.status.value})
    ctx.db.flush()
    live(ctx.db, po.location_id, "inventory")
    ctx.db.commit()
    return _po_out(ctx, po)


@router.post("/purchase-orders/{po_id}/cancel", response_model=POOut)
def cancel_po(po_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    po = _po(ctx, po_id, lock=True)
    if po.status not in (PurchaseOrderStatus.DRAFT, PurchaseOrderStatus.SENT):
        raise Conflict("Only orders with nothing received can be cancelled", code="po_locked")
    po.status = PurchaseOrderStatus.CANCELLED
    audit(ctx, "inventory.po_cancelled", entity_type="purchase_order", entity_id=po.id, location_id=po.location_id)
    ctx.db.commit()
    return _po_out(ctx, po)
