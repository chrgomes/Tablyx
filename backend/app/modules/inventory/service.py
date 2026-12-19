"""Inventory engine: units, stock movements, recipe deduction when items are sent to the kitchen, reversal on
voids, receiving with weighted-average cost, counts, valuation and food cost.

Every stock change goes through :func:`move`, which locks the location's stock row, writes the ledger row and
keeps the low-stock flag current. Deduction is hooked into ``kitchen.fire`` (every channel sends items to the
kitchen through it), so POS, online, QR and catering orders all deduct the same way."""
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import utcnow
from app.core.errors import AppError
from app.models import (
    InventoryItem,
    InventoryStock,
    KitchenTicket,
    KitchenTicketItem,
    Order,
    OrderItem,
    Product,
    ProductVariant,
    RecipeLine,
    StockMovement,
)
from app.models.enums import MovementKind, StockUnit, TicketItemStatus, TicketStatus

# ---------- units ----------
_MASS = {StockUnit.G: Decimal(1), StockUnit.KG: Decimal(1000), StockUnit.LB: Decimal("453.59237"),
         StockUnit.OZ: Decimal("28.349523125")}
_VOLUME = {StockUnit.ML: Decimal(1), StockUnit.L: Decimal(1000), StockUnit.FL_OZ: Decimal("29.5735295625")}
Q4 = Decimal("0.0001")


def family(u: StockUnit) -> str:
    return "mass" if u in _MASS else "volume" if u in _VOLUME else "count"


def convert(qty: Decimal, frm: StockUnit, to: StockUnit) -> Decimal:
    if frm == to:
        return Decimal(qty)
    for table in (_MASS, _VOLUME):
        if frm in table and to in table:
            return Decimal(qty) * table[frm] / table[to]
    raise AppError(f"Cannot convert {frm.value} to {to.value}", code="unit_mismatch")


def compatible(a: StockUnit, b: StockUnit) -> bool:
    return family(a) == family(b)


def cents(v: Decimal) -> int:
    return int(Decimal(v).quantize(Decimal(1), rounding=ROUND_HALF_UP))


# ---------- stock ----------
def stock_row(db: Session, item_id: uuid.UUID, location_id: uuid.UUID, *, lock: bool = True) -> InventoryStock:
    q = select(InventoryStock).where(InventoryStock.item_id == item_id, InventoryStock.location_id == location_id)
    if lock:
        q = q.with_for_update()
    row = db.scalar(q)
    if row is None:
        row = InventoryStock(item_id=item_id, location_id=location_id, on_hand=Decimal(0))
        db.add(row)
        db.flush()
    return row


def is_low(row: InventoryStock) -> bool:
    return row.reorder_point is not None and row.on_hand <= row.reorder_point


@dataclass
class MoveResult:
    movement: StockMovement
    became_low: bool


def move(db: Session, item: InventoryItem, location_id: uuid.UUID, kind: MovementKind, qty: Decimal, *,
         unit_cost: Decimal | None = None, reason: str | None = None, order_id: uuid.UUID | None = None,
         order_item_id: uuid.UUID | None = None, purchase_order_id: uuid.UUID | None = None,
         reverses_id: uuid.UUID | None = None, employee_id: uuid.UUID | None = None) -> MoveResult:
    """Change one item's stock at one location by ``qty`` (signed, stock unit) and record it."""
    qty = Decimal(qty).quantize(Q4)
    row = stock_row(db, item.id, location_id)
    was_low = is_low(row)
    row.on_hand = (row.on_hand + qty).quantize(Q4)
    cost = Decimal(item.cost_cents if unit_cost is None else unit_cost)
    m = StockMovement(location_id=location_id, item_id=item.id, kind=kind, quantity=qty, unit_cost_cents=cost,
                      value_cents=cents(qty * cost), on_hand_after=row.on_hand, reason=reason, order_id=order_id,
                      order_item_id=order_item_id, purchase_order_id=purchase_order_id, reverses_id=reverses_id,
                      employee_id=employee_id)
    db.add(m)
    low = is_low(row)
    if low and not was_low:
        row.low_since = utcnow()
    elif not low:
        row.low_since = None
    return MoveResult(m, low and not was_low)


def _notify_low(db: Session, location_id: uuid.UUID) -> None:
    from app.modules.kitchen.realtime import notify

    notify(db, location_id, "inventory")


# ---------- recipes ----------
def _recipe_index(db: Session, product_ids: set[uuid.UUID], modifier_ids: set[uuid.UUID]) -> tuple[dict, dict]:
    by_product: dict[uuid.UUID, list[RecipeLine]] = defaultdict(list)
    by_modifier: dict[uuid.UUID, list[RecipeLine]] = defaultdict(list)
    if product_ids:
        for ln in db.scalars(select(RecipeLine).where(RecipeLine.product_id.in_(product_ids))):
            by_product[ln.product_id].append(ln)
    if modifier_ids:
        for ln in db.scalars(select(RecipeLine).where(RecipeLine.modifier_id.in_(modifier_ids))):
            by_modifier[ln.modifier_id].append(ln)
    return by_product, by_modifier


def _lines_for_product(lines: list[RecipeLine], variant_id: uuid.UUID | None) -> list[RecipeLine]:
    """A variant's own lines replace the product's general lines for the same ingredient."""
    general = [ln for ln in lines if ln.variant_id is None]
    specific = [ln for ln in lines if variant_id is not None and ln.variant_id == variant_id]
    overridden = {ln.item_id for ln in specific}
    return [ln for ln in general if ln.item_id not in overridden] + specific


def requirements(db: Session, items: list[OrderItem]) -> dict[uuid.UUID, dict[uuid.UUID, Decimal]]:
    """order item id -> {inventory item id: quantity in the item's unit}."""
    pids, mids = set(), set()
    for it in items:
        if it.components:
            pids.update(uuid.UUID(c["product_id"]) for c in it.components if c.get("product_id"))
        elif it.product_id:
            pids.add(it.product_id)
        mids.update(m.modifier_id for m in it.modifiers if m.modifier_id)
    if not pids and not mids:
        return {}
    by_product, by_modifier = _recipe_index(db, pids, mids)
    needed = [ln.item_id for v in (*by_product.values(), *by_modifier.values()) for ln in v]
    inv = {i.id: i for i in db.scalars(select(InventoryItem).where(InventoryItem.id.in_(needed)))} if needed else {}
    out: dict[uuid.UUID, dict[uuid.UUID, Decimal]] = {}
    for it in items:
        acc: dict[uuid.UUID, Decimal] = defaultdict(Decimal)

        def add(lines: list[RecipeLine], times: Decimal, acc=acc) -> None:  # noqa: ANN001
            for ln in lines:
                ii = inv.get(ln.item_id)
                if ii is not None and ii.is_active:
                    acc[ii.id] += convert(ln.quantity, ln.unit, ii.unit) * times

        if it.components:
            for c in it.components:
                if c.get("product_id"):
                    add(_lines_for_product(by_product.get(uuid.UUID(c["product_id"]), []), None),
                        Decimal(c["quantity"]))
        elif it.product_id:
            add(_lines_for_product(by_product.get(it.product_id, []), it.variant_id), Decimal(it.quantity))
        for m in it.modifiers:
            if m.modifier_id:
                add(by_modifier.get(m.modifier_id, []), Decimal(it.quantity))
        if acc:
            out[it.id] = dict(acc)
    return out


# ---------- hooks from the kitchen ----------
def deduct_for_fire(db: Session, order: Order, items: list[OrderItem]) -> None:
    """Items were sent to the kitchen: take their recipe quantities out of the location's stock."""
    reqs = requirements(db, items)
    if not reqs:
        return
    inv = {i.id: i for i in db.scalars(select(InventoryItem).where(
        InventoryItem.id.in_({iid for r in reqs.values() for iid in r})))}
    any_low = False
    # lock stock rows in a stable order (concurrent sends on the same ingredients cannot deadlock)
    flat = sorted(((iid, oi, q) for oi, r in reqs.items() for iid, q in r.items()),
                  key=lambda x: (str(x[0]), str(x[1])))
    for iid, oi, q in flat:
        res = move(db, inv[iid], order.location_id, MovementKind.SALE, -q, order_id=order.id, order_item_id=oi,
                   employee_id=None)
        any_low |= res.became_low
    db.flush()
    if any_low:
        _notify_low(db, order.location_id)


def waste_for_remake(db: Session, order: Order, item: OrderItem, reason: str,
                     employee_id: uuid.UUID | None) -> None:
    """An item is made again (Phase 7b): its recipe comes out of stock once more, recorded as waste (the guest is
    billed once, so the extra portion is not a sale)."""
    reqs = requirements(db, [item]).get(item.id)
    if not reqs:
        return
    inv = {i.id: i for i in db.scalars(select(InventoryItem).where(InventoryItem.id.in_(set(reqs))))}
    any_low = False
    for iid in sorted(reqs, key=str):
        res = move(db, inv[iid], order.location_id, MovementKind.WASTE, -reqs[iid], reason=reason,
                   order_id=order.id, order_item_id=item.id, employee_id=employee_id)
        any_low |= res.became_low
    db.flush()
    if any_low:
        _notify_low(db, order.location_id)


def was_made(db: Session, order_item_id: uuid.UUID) -> bool:
    """Has the kitchen started on this item? (Its ticket is being prepared or done, or it was marked ready.)"""
    rows = db.execute(select(KitchenTicketItem.status, KitchenTicket.status).join(
        KitchenTicket, KitchenTicket.id == KitchenTicketItem.ticket_id).where(
        KitchenTicketItem.order_item_id == order_item_id)).all()
    return any(ti == TicketItemStatus.READY or t in (TicketStatus.PREPARING, TicketStatus.DONE) for ti, t in rows)


def reverse_item(db: Session, order: Order, item: OrderItem, *, made: bool, employee_id: uuid.UUID | None) -> None:
    """A sent item was voided. Not started: the ingredients go back to stock. Already made: they are waste."""
    sales = db.scalars(select(StockMovement).where(
        StockMovement.order_item_id == item.id, StockMovement.kind == MovementKind.SALE)).all()
    if not sales:
        return
    reversed_ids = set(db.scalars(select(StockMovement.reverses_id).where(
        StockMovement.reverses_id.in_([s.id for s in sales]))))
    any_low = False
    for s in sorted(sales, key=lambda m: str(m.item_id)):
        if s.id in reversed_ids:
            continue
        ii = db.get(InventoryItem, s.item_id)
        move(db, ii, s.location_id, MovementKind.SALE_RETURN, -s.quantity, unit_cost=s.unit_cost_cents,
             reason="Voided before preparation" if not made else "Voided after preparation", order_id=order.id,
             order_item_id=item.id, reverses_id=s.id, employee_id=employee_id)
        if made:
            res = move(db, ii, s.location_id, MovementKind.WASTE, s.quantity, unit_cost=s.unit_cost_cents,
                       reason=f"Void: {item.name}" + (f" ({item.void_reason})" if item.void_reason else ""),
                       order_id=order.id, order_item_id=item.id, employee_id=employee_id)
            any_low |= res.became_low
    db.flush()
    if any_low:
        _notify_low(db, order.location_id)


def reverse_order(db: Session, order: Order) -> None:
    for it in order.items:
        if it.sent_at is not None:
            reverse_item(db, order, it, made=was_made(db, it.id), employee_id=it.voided_by_employee_id)


# ---------- receiving and cost ----------
def receive(db: Session, item: InventoryItem, location_id: uuid.UUID, qty: Decimal, unit_cost: Decimal, *,
            purchase_order_id: uuid.UUID | None = None, reason: str | None = None,
            employee_id: uuid.UUID | None = None) -> StockMovement:
    """Stock in at ``unit_cost`` (cents per stock unit); the item's cost becomes the weighted average."""
    total_on_hand = db.scalar(select(func.coalesce(func.sum(InventoryStock.on_hand), 0)).where(
        InventoryStock.item_id == item.id)) or Decimal(0)
    base = max(Decimal(total_on_hand), Decimal(0))
    if base + qty > 0:
        item.cost_cents = ((base * Decimal(item.cost_cents) + qty * unit_cost) / (base + qty)).quantize(Q4)
    res = move(db, item, location_id, MovementKind.RECEIVE, qty, unit_cost=unit_cost, reason=reason,
               purchase_order_id=purchase_order_id, employee_id=employee_id)
    return res.movement


def recipe_cost(db: Session, lines: list[RecipeLine]) -> Decimal:
    if not lines:
        return Decimal(0)
    inv = {i.id: i for i in db.scalars(select(InventoryItem).where(InventoryItem.id.in_({ln.item_id for ln in lines})))}
    total = Decimal(0)
    for ln in lines:
        ii = inv.get(ln.item_id)
        if ii is not None:
            total += convert(ln.quantity, ln.unit, ii.unit) * Decimal(ii.cost_cents)
    return total


def product_costs(db: Session, restaurant_id: uuid.UUID | None = None) -> list[dict]:
    """Recipe cost and food-cost % for each active product (and each of its variants)."""
    q = select(Product).where(Product.is_active.is_(True))
    if restaurant_id:
        q = q.where(Product.restaurant_id == restaurant_id)
    products = db.scalars(q.order_by(Product.name)).all()
    by_product, _ = _recipe_index(db, {p.id for p in products}, set())
    variants: dict[uuid.UUID, list[ProductVariant]] = defaultdict(list)
    if products:
        for v in db.scalars(select(ProductVariant).where(ProductVariant.product_id.in_([p.id for p in products]),
                                                         ProductVariant.is_active.is_(True))):
            variants[v.product_id].append(v)
    out = []
    for p in products:
        lines = by_product.get(p.id, [])
        for v in (variants.get(p.id) or [None]):
            price = v.price_cents if v else p.base_price_cents
            cost = recipe_cost(db, _lines_for_product(lines, v.id if v else None))
            out.append({
                "product_id": p.id, "variant_id": v.id if v else None, "name": p.name,
                "variant_name": v.name if v else None, "price_cents": price, "cost_cents": cents(cost),
                "food_cost_percent": float(round(cost / price * 100, 1)) if price else None,
                "has_recipe": bool(lines),
            })
    return out


def usage_summary(db: Session, location_id: uuid.UUID, start: datetime, end: datetime) -> dict[str, int]:
    """Cost of stock by movement kind over a period (cents, positive numbers)."""
    rows = db.execute(select(StockMovement.kind, func.coalesce(func.sum(StockMovement.value_cents), 0)).where(
        StockMovement.location_id == location_id, StockMovement.created_at >= start, StockMovement.created_at < end,
    ).group_by(StockMovement.kind)).all()
    by = {k: int(v) for k, v in rows}
    return {
        "usage_cents": -(by.get(MovementKind.SALE, 0) + by.get(MovementKind.SALE_RETURN, 0)),
        "waste_cents": -by.get(MovementKind.WASTE, 0),
        "received_cents": by.get(MovementKind.RECEIVE, 0),
        "adjustment_cents": by.get(MovementKind.ADJUSTMENT, 0),
        "count_variance_cents": by.get(MovementKind.COUNT, 0),
    }
