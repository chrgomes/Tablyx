"""Order management engine. Every ordering channel (POS now; online, QR, catering later)
creates and mutates orders through these functions so pricing and rules stay in one place."""
import uuid

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit
from app.core.deps import Ctx, utcnow
from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.core.permissions import P
from app.core.security import pin_lookup_key
from app.models import (
    DiningTable, Employee, Location, Modifier, ModifierGroup, Order, OrderItem, OrderItemModifier, OrderTax, Product,
    TaxRate,
)
from app.models.enums import ENABLED_CHANNELS, OrderChannel, OrderItemStatus, OrderStatus
from app.modules.menu.catalog import price_for_location, selling
from app.modules.orders import pricing
from app.modules.orders.schemas import Approval, ItemIn, OrderCreate
from app.modules.platform import billing

EDITABLE = (OrderStatus.OPEN, OrderStatus.HELD)


# ---------- access ----------
def can_see(ctx: Ctx, order: Order) -> bool:
    p = ctx.principal
    if not p.can_access_location(order.location_id):
        return False
    if p.has(P.ORDERS_VIEW_ALL) or p.employee_id in (order.server_employee_id, order.created_by_employee_id):
        return True
    # catering deposits and balances are taken at the counter by whoever can take payments
    return order.channel == OrderChannel.CATERING and (p.has(P.PAYMENTS_TAKE) or p.has(P.CATERING_MANAGE))


def load(ctx: Ctx, order_id: uuid.UUID, *, for_update: bool = False) -> Order:
    q = select(Order).where(Order.id == order_id)
    if for_update:
        q = q.with_for_update().execution_options(populate_existing=True)
    order = ctx.db.scalar(q)
    if order is None or not can_see(ctx, order):
        raise NotFound("Order not found")
    return order


def load_editable(ctx: Ctx, order_id: uuid.UUID) -> Order:
    order = load(ctx, order_id, for_update=True)
    if order.status not in EDITABLE:
        raise Conflict(f"Order is {order.status.value}", code="order_not_editable")
    return order


def authorize(ctx: Ctx, perm: P, approval: Approval | None, location_id: uuid.UUID) -> uuid.UUID:
    """Return the employee authorising `perm`: the actor if they hold it, otherwise a manager
    who enters their PIN on this terminal (manager approval)."""
    p = ctx.principal
    if p.has(perm):
        return p.employee_id
    if approval is None:
        raise Forbidden("Manager approval required", code="approval_required", details={"permission": perm})
    approver = ctx.db.scalar(select(Employee).where(Employee.pin_lookup == pin_lookup_key(ctx.tenant_id, approval.pin)))
    if (approver is None or not approver.is_active or perm not in (approver.role.permissions or [])
            or not (approver.role.all_locations or location_id in approver.location_ids)):
        audit(ctx, "approval.denied", data={"permission": perm.value})
        ctx.db.commit()
        raise Forbidden("Approval PIN is not valid for this action", code="approval_invalid")
    return approver.id


# ---------- pricing ----------
def recalculate(ctx: Ctx, order: Order) -> None:
    rates = ctx.db.scalars(select(TaxRate).where(TaxRate.location_id == order.location_id,
                                                 TaxRate.is_active.is_(True)).order_by(TaxRate.sort_order)).all()
    from app.modules.giftcards import service as giftcards

    giftcards.lines_changed(ctx.db, order)
    active = [i for i in order.items if i.status != OrderItemStatus.VOIDED]
    gift = sum(i.line_total_cents for i in active if i.gift_card_id)  # gift cards: not taxed, not discounted
    lines = [pricing.Line(i.tax_category_id, i.line_total_cents) for i in active if not i.gift_card_id]
    totals = pricing.compute(
        lines, [pricing.Rate(r.id, r.name, r.rate_percent, frozenset(c.tax_category_id for c in r.categories))
                for r in rates],
        order.discount_type, order.discount_value, order.delivery_fee_cents or 0)
    order.subtotal_cents = totals.subtotal_cents + gift
    order.discount_cents = totals.discount_cents
    order.tax_cents = totals.tax_cents
    order.total_cents = totals.total_cents + gift
    order.gift_card_cents = gift
    order.taxes = [OrderTax(tax_rate_id=t.rate.id, name=t.rate.name, rate_percent=t.rate.rate_percent,
                            taxable_cents=t.taxable_cents, amount_cents=t.amount_cents) for t in totals.taxes]
    order.updated_at = utcnow()  # also bumps the version even when only children changed
    if (order.paid_cents or 0) > order.total_cents:
        raise Conflict("The order would total less than what has been paid; refund a payment first",
                       code="total_below_paid", details={"paid_cents": order.paid_cents})


# ---------- items ----------
def build_item(ctx: Ctx, location_id: uuid.UUID, data: ItemIn, offered: set[uuid.UUID],
               prices: dict | None = None) -> OrderItem:
    """``offered`` and ``prices``: what the location sells now (see ``catalog.selling``)."""
    product = ctx.db.get(Product, data.product_id)
    priced = price_for_location(product, location_id, prices) if product else None
    if priced is None or product.id not in offered:
        raise AppError("Product is not available at this location", code="product_unavailable",
                       details={"product_id": str(data.product_id)})

    variant = None
    if priced.variants:
        if data.variant_id is None:
            raise AppError(f"Choose a size/variant for {product.name}", code="variant_required")
        variant = next((v for v in priced.variants if v.id == data.variant_id), None)
        if variant is None:
            raise AppError("Variant is not available", code="variant_unavailable")
    elif data.variant_id is not None:
        raise AppError("This product has no variants", code="variant_unavailable")

    groups = {g.id: g for g in ctx.db.scalars(select(ModifierGroup).where(
        ModifierGroup.id.in_(product.modifier_group_ids), ModifierGroup.is_active.is_(True)))}
    chosen: dict[uuid.UUID, list[Modifier]] = {gid: [] for gid in groups}
    seen = set()
    for m in data.modifiers:
        if m.modifier_id in seen:
            raise AppError("A modifier was selected twice", code="modifier_invalid")
        seen.add(m.modifier_id)
        mod = ctx.db.get(Modifier, m.modifier_id)
        if mod is None or not mod.is_active or mod.group_id not in groups:
            raise AppError("Modifier is not available for this product", code="modifier_invalid",
                           details={"modifier_id": str(m.modifier_id)})
        chosen[mod.group_id].append(mod)
    for gid, g in groups.items():
        n = len(chosen[gid])
        if n < g.min_select:
            raise AppError(f"{g.display_name or g.name}: choose at least {g.min_select}", code="modifier_required",
                           details={"modifier_group_id": str(gid)})
        if g.max_select is not None and n > g.max_select:
            raise AppError(f"{g.display_name or g.name}: choose at most {g.max_select}", code="modifier_too_many",
                           details={"modifier_group_id": str(gid)})

    unit = priced.variant_price(variant) if variant else priced.price_cents
    order_ = [gid for gid in product.modifier_group_ids if gid in groups]  # the product's order of groups
    mods = [mod for gid in order_ for mod in chosen[gid]]
    mods_cents = sum(m.price_delta_cents for m in mods)
    item = OrderItem(
        product_id=product.id, variant_id=variant.id if variant else None, tax_category_id=product.tax_category_id,
        name=product.name, variant_name=variant.name if variant else None, unit_price_cents=unit,
        modifiers_cents=mods_cents, quantity=data.quantity,
        line_total_cents=pricing.line_total(unit, mods_cents, data.quantity),
        notes=data.notes, seat=data.seat, course=data.course, status=OrderItemStatus.PENDING,
        added_by_employee_id=ctx.principal.employee_id,
        components=deal_components(product.name, mods, data.quantity),
    )
    item.modifiers = [OrderItemModifier(modifier_id=m.id, group_name=groups[m.group_id].name, name=m.name,
                                        price_delta_cents=m.price_delta_cents) for m in mods]
    return item


def deal_components(deal_name: str, mods: list[Modifier], quantity: int) -> list[dict] | None:
    """A meal deal (a product whose choices make products): what the kitchen makes, in the order chosen. Other
    choices (milk, extra shot) belong to the item chosen before them, or to the first item if none was yet.
    None for an ordinary product."""
    if not any(m.product_id for m in mods):
        return None
    out: list[dict] = []
    waiting: list[str] = []
    for m in mods:
        if m.product_id:
            out.append({"product_id": str(m.product_id), "name": m.name,
                        "quantity": quantity, "modifiers": waiting, "deal": deal_name})
            waiting = []
        elif out:
            out[-1]["modifiers"].append(m.name)
        else:
            waiting.append(m.name)
    return out


def add_items(ctx: Ctx, order: Order, items: list[ItemIn]) -> list[OrderItem]:
    now = selling(ctx.db, order.location_id)  # a truck: the current stop's menu and prices
    built = [build_item(ctx, order.location_id, i, now.offered, now.prices) for i in items]
    for item in built:
        order.items.append(item)
    return built


def check_table(ctx: Ctx, table_id: uuid.UUID, location_id: uuid.UUID) -> DiningTable:
    t = ctx.db.get(DiningTable, table_id)
    if t is None or t.location_id != location_id or not t.is_active:
        raise AppError("Table not found at this location", code="invalid_table")
    if t.out_of_service:
        raise AppError(f"Table {t.label} is out of service", code="table_out_of_service")
    return t


def next_order_number(ctx: Ctx, location_id: uuid.UUID) -> int:
    return ctx.db.execute(text(
        "INSERT INTO location_counters (tenant_id, location_id, name, value) VALUES (:t, :l, 'order', 1) "
        "ON CONFLICT (location_id, name) DO UPDATE SET value = location_counters.value + 1 RETURNING value"),
        {"t": ctx.tenant_id, "l": location_id}).scalar_one()


# ---------- lifecycle ----------
def create(ctx: Ctx, body: OrderCreate) -> tuple[Order, bool]:
    """Returns (order, created). Retrying with the same client_order_id returns the original order."""
    p = ctx.principal
    location_id = p.location_id
    if body.client_order_id:
        existing = ctx.db.scalar(select(Order).where(Order.client_order_id == body.client_order_id))
        if existing is not None:
            if not can_see(ctx, existing):
                raise Conflict("Order id already used", code="duplicate")
            return existing, False
    if body.channel not in ENABLED_CHANNELS:
        raise AppError(f"The {body.channel.value} channel is not available yet", code="channel_unavailable")
    billing.ensure_can_take_orders(ctx.db, p.tenant_id)  # read-only accounts take no new orders (8b)
    if body.table_id:
        if body.channel != OrderChannel.DINE_IN:
            raise AppError("Only dine-in orders have a table", code="invalid_table")
        check_table(ctx, body.table_id, location_id)
    check_dine_option(body.channel, body.dine_option)

    order = Order(
        location_id=location_id, order_number=next_order_number(ctx, location_id),
        client_order_id=body.client_order_id, channel=body.channel, table_id=body.table_id,
        guest_count=body.guest_count, customer_name=body.customer_name, customer_phone=body.customer_phone,
        notes=body.notes, dine_option=body.dine_option,
        server_employee_id=p.employee_id, created_by_employee_id=p.employee_id,
        device_id=p.device_id, status=OrderStatus.OPEN,
    )
    ctx.db.add(order)
    from app.modules.stops.service import stamp

    stamp(ctx.db, order)  # the truck stop it is sold at (quick service part 2)
    if body.items:
        add_items(ctx, order, body.items)
    recalculate(ctx, order)
    try:
        ctx.db.flush()
    except IntegrityError:
        ctx.db.rollback()
        existing = ctx.db.scalar(select(Order).where(Order.client_order_id == body.client_order_id))
        if existing is not None and can_see(ctx, existing):
            return existing, False
        raise
    audit(ctx, "order.created", entity_type="order", entity_id=order.id,
          data={"order_number": order.order_number, "channel": order.channel.value, "items": len(order.items)})
    return order, True


def check_dine_option(channel: OrderChannel, dine_option: str | None) -> None:
    """"Here or to go" belongs to counter orders, which the POS opens as takeout."""
    if dine_option is not None and channel != OrderChannel.TAKEOUT:
        raise AppError("Only counter (takeout) orders can be marked here or to go", code="invalid_dine_option")


def send_pending(db, order: Order, *, rush: bool = False) -> tuple[list[OrderItem], list]:  # noqa: ANN001
    """Fire the order's pending items to the kitchen. Returns the items sent and the tickets made."""
    from app.modules.kitchen import service as kitchen

    pending = [i for i in order.items if i.status == OrderItemStatus.PENDING]
    if not pending:
        return [], []
    ts = utcnow()
    for i in pending:
        i.status = OrderItemStatus.SENT
        i.sent_at = ts
    if order.status == OrderStatus.HELD:
        order.status = OrderStatus.OPEN
    order.updated_at = ts
    return pending, kitchen.fire(db, order, pending, rush=rush)


def fires_after_payment(db, order: Order) -> bool:  # noqa: ANN001
    """Quick service: a counter order at a location set to "send to the kitchen after payment" goes to the kitchen
    once it is fully paid. Online, QR, delivery and catering orders keep their own flow."""
    if order.channel != OrderChannel.TAKEOUT or order.online_state is not None:
        return False
    loc = db.get(Location, order.location_id)
    return bool(loc and loc.fire_after_payment)
