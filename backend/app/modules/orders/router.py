import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, or_, select

from app.core.audit import audit
from app.core.deps import Ctx, get_ctx, require_pos, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.core.permissions import P
from app.core.schemas import Schema
from app.models import Employee, ItemRemake, Order, OrderItem
from app.models.enums import OrderChannel, OrderItemStatus, OrderStatus, PaymentStatus, VoidCode
from app.modules.common import apply_patch
from app.modules.menu.catalog import location_menu
from app.modules.kitchen import service as kitchen
from app.modules.orders import service as svc
from app.modules.orders.schemas import (
    AddItemsIn, DiscountIn, ItemPatch, OrderCreate, OrderOut, OrderPage, OrderPatch, OrderSummaryOut, RemoveDiscountIn,
    RemakeIn, TransferIn, VoidIn,
)

router = APIRouter(tags=["orders"])
POS = require_pos(P.POS_ACCESS, P.ORDERS_CREATE)


def _out(order: Order) -> OrderOut:
    return OrderOut.model_validate(order)


def _commit(ctx: Ctx, order: Order) -> OrderOut:
    ctx.db.commit()
    return _out(order)


def _item(order: Order, item_id: uuid.UUID) -> OrderItem:
    item = next((i for i in order.items if i.id == item_id), None)
    if item is None:
        raise NotFound("Item not found on this order")
    return item


def _release_offers(ctx: Ctx, order: Order) -> None:
    """Give back a loyalty reward or promo code used as the order's discount."""
    from app.modules.customers import service as crm
    from app.modules.online import promos

    crm.release(ctx.db, order, employee_id=ctx.principal.employee_id, clear_discount=False)
    if order.promo_code_id:
        promos.release(ctx.db, order)
        order.promo_code_id = None


# ---------- POS catalog ----------
@router.get("/pos/menu")
def pos_menu(ctx: Ctx = Depends(require_pos(P.POS_ACCESS))):
    """Everything a terminal needs to take orders at its location, in one cacheable payload."""
    return location_menu(ctx.db, ctx.principal.location_id)


# ---------- queries ----------
@router.get("/orders", response_model=OrderPage)
def list_orders(
    status: list[OrderStatus] = Query(default=[]),
    channel: OrderChannel | None = None,
    exclude_channel: list[OrderChannel] = Query(default=[]),
    table_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    q: str | None = Query(default=None, max_length=60),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: Ctx = Depends(get_ctx),
):
    p = ctx.principal
    stmt = select(Order)
    if p.scope == "pos":
        stmt = stmt.where(Order.location_id == p.location_id)
    elif location_id:
        p.require_location(location_id)
        stmt = stmt.where(Order.location_id == location_id)
    elif not p.all_locations:
        stmt = stmt.where(Order.location_id.in_(p.location_ids or [uuid.UUID(int=0)]))
    if not p.has(P.ORDERS_VIEW_ALL):
        stmt = stmt.where(or_(Order.server_employee_id == p.employee_id, Order.created_by_employee_id == p.employee_id))
    if status:
        stmt = stmt.where(Order.status.in_(status))
    if channel:
        stmt = stmt.where(Order.channel == channel)
    if exclude_channel:
        stmt = stmt.where(Order.channel.notin_(exclude_channel))
    if table_id:
        stmt = stmt.where(Order.table_id == table_id)
    if since:
        stmt = stmt.where(Order.opened_at >= since)
    if until:
        stmt = stmt.where(Order.opened_at < until)
    if q:
        conds = [Order.customer_name.ilike(f"%{q}%")]
        if q.isdigit():
            conds.append(Order.order_number == int(q))
        stmt = stmt.where(or_(*conds))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = ctx.db.scalars(stmt.order_by(Order.opened_at.desc()).limit(limit).offset(offset)).all()
    items = [OrderSummaryOut.model_validate(o).model_copy(update={
        "item_count": sum(i.quantity for i in o.items if i.status != OrderItemStatus.VOIDED)}) for o in rows]
    return OrderPage(items=items, total=total)


@router.get("/orders/{order_id}", response_model=OrderOut)
def get_order(order_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    return _out(svc.load(ctx, order_id))


# ---------- creation & edits (terminal only) ----------
@router.post("/orders", response_model=OrderOut, status_code=201)
def create_order(body: OrderCreate, response: Response, ctx: Ctx = Depends(POS)):
    order, created = svc.create(ctx, body)
    if not created:
        response.status_code = 200
    return _commit(ctx, order)


@router.patch("/orders/{order_id}", response_model=OrderOut)
def patch_order(order_id: uuid.UUID, body: OrderPatch, ctx: Ctx = Depends(POS)):
    order = svc.load_editable(ctx, order_id)
    data = body.model_dump(exclude_unset=True)
    if data.get("table_id"):
        if order.channel != OrderChannel.DINE_IN:
            raise AppError("Only dine-in orders have a table", code="invalid_table")
        svc.check_table(ctx, data["table_id"], order.location_id)
    if data.get("dine_option"):
        svc.check_dine_option(order.channel, data["dine_option"])
    changes = apply_patch(order, data)
    if "table_id" in changes:
        audit(ctx, "order.table_changed", entity_type="order", entity_id=order.id, data=changes["table_id"])
    return _commit(ctx, order)


@router.post("/orders/{order_id}/items", response_model=OrderOut)
def add_items(order_id: uuid.UUID, body: AddItemsIn, ctx: Ctx = Depends(POS)):
    order = svc.load_editable(ctx, order_id)
    svc.add_items(ctx, order, body.items)
    svc.recalculate(ctx, order)
    return _commit(ctx, order)


@router.patch("/orders/{order_id}/items/{item_id}", response_model=OrderOut)
def patch_item(order_id: uuid.UUID, item_id: uuid.UUID, body: ItemPatch, ctx: Ctx = Depends(POS)):
    order = svc.load_editable(ctx, order_id)
    item = _item(order, item_id)
    if item.status != OrderItemStatus.PENDING:
        raise Conflict("Sent items cannot be changed; void and re-add instead", code="item_sent")
    apply_patch(item, body.model_dump(exclude_unset=True))
    item.line_total_cents = svc.pricing.line_total(item.unit_price_cents, item.modifiers_cents, item.quantity)
    if item.components and all("deal" in c for c in item.components):  # a meal deal: one of each per deal
        item.components = [{**c, "quantity": item.quantity} for c in item.components]
    svc.recalculate(ctx, order)
    return _commit(ctx, order)


@router.delete("/orders/{order_id}/items/{item_id}", response_model=OrderOut)
def remove_item(order_id: uuid.UUID, item_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    """Remove an unsent item. Sent items must be voided (with reason and permission)."""
    order = svc.load_editable(ctx, order_id)
    item = _item(order, item_id)
    if item.status != OrderItemStatus.PENDING:
        raise Conflict("Item was sent to the kitchen; void it instead", code="item_sent")
    order.items.remove(item)
    svc.recalculate(ctx, order)
    return _commit(ctx, order)


@router.post("/orders/{order_id}/items/{item_id}/void", response_model=OrderOut)
def void_item(order_id: uuid.UUID, item_id: uuid.UUID, body: VoidIn, ctx: Ctx = Depends(POS)):
    order = svc.load_editable(ctx, order_id)
    item = _item(order, item_id)
    if item.status == OrderItemStatus.VOIDED:
        raise Conflict("Item already voided", code="already_voided")
    approver = svc.authorize(ctx, P.ORDERS_VOID, body.approval, order.location_id)
    was_sent = item.status == OrderItemStatus.SENT
    item.status = OrderItemStatus.VOIDED
    item.voided_at = utcnow()
    item.voided_by_employee_id = approver
    item.void_reason = body.reason
    item.void_code = body.code
    svc.recalculate(ctx, order)
    if was_sent:
        kitchen.item_voided(ctx.db, order, item)
    audit(ctx, "order.item_voided", entity_type="order", entity_id=order.id, data={
        "item_id": str(item.id), "name": item.name, "quantity": item.quantity, "amount_cents": item.line_total_cents,
        "reason": body.reason, "code": body.code.value if body.code else None, "approved_by": str(approver)})
    return _commit(ctx, order)


@router.post("/orders/{order_id}/items/{item_id}/remake", response_model=OrderOut)
def remake_item(order_id: uuid.UUID, item_id: uuid.UUID, body: RemakeIn, ctx: Ctx = Depends(POS)):
    """Make a sent item again (Phase 7b): a new kitchen ticket for it, the bill unchanged, the extra portion recorded
    as waste and the reason kept for order accuracy. Works on open and closed orders (a guest may come back)."""
    from app.modules.inventory import service as inventory

    order = svc.load(ctx, order_id, for_update=True)
    if order.status == OrderStatus.VOIDED:
        raise Conflict("Order is voided", code="order_not_editable")
    item = _item(order, item_id)
    if item.status != OrderItemStatus.SENT:
        raise Conflict("Only items sent to the kitchen can be remade", code="item_not_sent")
    if body.code in (VoidCode.CUSTOMER_CHANGED_MIND, VoidCode.OUT_OF_STOCK):
        raise AppError("Void the item instead: a remake is the same item made again", code="invalid_remake_reason")
    approver = svc.authorize(ctx, P.ORDERS_VOID, body.approval, order.location_id)
    ctx.db.add(ItemRemake(location_id=order.location_id, order_id=order.id, order_item_id=item.id,
                          product_id=item.product_id, name=item.name, quantity=item.quantity, code=body.code,
                          note=body.note, employee_id=ctx.principal.employee_id, approved_by_employee_id=approver))
    inventory.waste_for_remake(ctx.db, order, item, f"Remake: {item.name} ({body.code.value.replace('_', ' ')})",
                               ctx.principal.employee_id)
    kitchen.fire(ctx.db, order, [item], rush=True, deduct=False)
    audit(ctx, "order.item_remade", entity_type="order", entity_id=order.id, location_id=order.location_id, data={
        "item_id": str(item.id), "name": item.name, "quantity": item.quantity, "code": body.code.value,
        "note": body.note, "approved_by": str(approver)})
    return _commit(ctx, order)


class SendIn(Schema):
    rush: bool = False


@router.post("/orders/{order_id}/send", response_model=OrderOut)
def send_order(order_id: uuid.UUID, body: SendIn | None = None, ctx: Ctx = Depends(POS)):
    """Fire pending items to the kitchen: one ticket per station (see kitchen routing), shown on
    kitchen screens and printed on the station's cloud printer."""
    order = svc.load_editable(ctx, order_id)
    pending, tickets = svc.send_pending(ctx.db, order, rush=bool(body and body.rush))
    if not pending:
        raise Conflict("Nothing new to send", code="nothing_to_send")
    audit(ctx, "order.sent", entity_type="order", entity_id=order.id,
          data={"items": len(pending), "tickets": len(tickets), "rush": bool(body and body.rush)})
    return _commit(ctx, order)


@router.post("/orders/{order_id}/hold", response_model=OrderOut)
def hold_order(order_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    order = svc.load_editable(ctx, order_id)
    order.status = OrderStatus.HELD
    return _commit(ctx, order)


@router.post("/orders/{order_id}/resume", response_model=OrderOut)
def resume_order(order_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    order = svc.load_editable(ctx, order_id)
    order.status = OrderStatus.OPEN
    return _commit(ctx, order)


@router.post("/orders/{order_id}/discount", response_model=OrderOut)
def apply_discount(order_id: uuid.UUID, body: DiscountIn, ctx: Ctx = Depends(POS)):
    order = svc.load_editable(ctx, order_id)
    approver = svc.authorize(ctx, P.ORDERS_DISCOUNT, body.approval, order.location_id)
    _release_offers(ctx, order)  # a manual discount replaces a loyalty reward or promo code
    order.discount_type, order.discount_value, order.discount_reason = body.type, body.value, body.reason
    svc.recalculate(ctx, order)
    audit(ctx, "order.discount_applied", entity_type="order", entity_id=order.id, data={
        "type": body.type.value, "value": str(body.value), "amount_cents": order.discount_cents,
        "reason": body.reason, "approved_by": str(approver)})
    return _commit(ctx, order)


@router.post("/orders/{order_id}/discount/remove", response_model=OrderOut)
def remove_discount(order_id: uuid.UUID, body: RemoveDiscountIn, ctx: Ctx = Depends(POS)):
    order = svc.load_editable(ctx, order_id)
    if order.discount_type is None:
        raise Conflict("Order has no discount", code="no_discount")
    # giving back a loyalty reward or promo code needs no approval; removing a manual discount does
    approver = (ctx.principal.employee_id if order.loyalty_reward or order.promo_code_id
                else svc.authorize(ctx, P.ORDERS_DISCOUNT, body.approval, order.location_id))
    _release_offers(ctx, order)
    order.discount_type = order.discount_value = order.discount_reason = None
    svc.recalculate(ctx, order)
    audit(ctx, "order.discount_removed", entity_type="order", entity_id=order.id, data={"approved_by": str(approver)})
    return _commit(ctx, order)


@router.post("/orders/{order_id}/transfer", response_model=OrderOut)
def transfer_order(order_id: uuid.UUID, body: TransferIn, ctx: Ctx = Depends(POS)):
    """Hand an order to another server and/or move it to another table."""
    order = svc.load_editable(ctx, order_id)
    if body.server_employee_id is None and body.table_id is None:
        raise AppError("Nothing to transfer", code="validation_error")
    approver = svc.authorize(ctx, P.ORDERS_TRANSFER, body.approval, order.location_id)
    data = {}
    if body.server_employee_id:
        target = ctx.db.get(Employee, body.server_employee_id)
        if (target is None or not target.is_active or P.POS_ACCESS not in (target.role.permissions or [])
                or not (target.role.all_locations or order.location_id in target.location_ids)):
            raise AppError("Employee cannot take orders at this location", code="invalid_employee")
        data["server"] = [str(order.server_employee_id), str(target.id)]
        order.server_employee_id = target.id
    if body.table_id:
        if order.channel != OrderChannel.DINE_IN:
            raise AppError("Only dine-in orders have a table", code="invalid_table")
        svc.check_table(ctx, body.table_id, order.location_id)
        data["table"] = [str(order.table_id), str(body.table_id)]
        order.table_id = body.table_id
    order.updated_at = utcnow()
    audit(ctx, "order.transferred", entity_type="order", entity_id=order.id, data={**data, "approved_by": str(approver)})
    return _commit(ctx, order)


@router.post("/orders/{order_id}/void", response_model=OrderOut)
def void_order(order_id: uuid.UUID, body: VoidIn, ctx: Ctx = Depends(POS)):
    order = svc.load_editable(ctx, order_id)
    from app.modules.payments.service import in_flight_cents

    if order.paid_cents > 0 or order.tip_cents > 0 or in_flight_cents(ctx.db, order.id):
        raise Conflict("Order has payments; refund them before voiding", code="order_has_payments")
    approver = svc.authorize(ctx, P.ORDERS_VOID, body.approval, order.location_id)
    ts = utcnow()
    for i in order.items:
        if i.status != OrderItemStatus.VOIDED:
            i.status, i.voided_at, i.voided_by_employee_id, i.void_reason = OrderItemStatus.VOIDED, ts, approver, body.reason
            i.void_code = body.code
    total_before = order.total_cents
    _release_offers(ctx, order)
    order.status, order.voided_at, order.void_reason = OrderStatus.VOIDED, ts, body.reason
    svc.recalculate(ctx, order)
    kitchen.order_voided(ctx.db, order)
    audit(ctx, "order.voided", entity_type="order", entity_id=order.id, data={
        "order_number": order.order_number, "total_cents": total_before, "reason": body.reason,
        "approved_by": str(approver)})
    return _commit(ctx, order)


@router.post("/orders/{order_id}/close", response_model=OrderOut)
def close_order(order_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    """Close a fully settled order. Orders close by themselves when a payment settles them and
    nothing is waiting to be sent; this closes the rest (e.g. paid before the last items were sent,
    or nothing to pay)."""
    order = svc.load_editable(ctx, order_id)
    if any(i.status == OrderItemStatus.PENDING for i in order.items):
        raise Conflict("Send or remove unsent items before closing", code="unsent_items")
    if order.balance_due_cents > 0:
        raise Conflict("Order has a balance due", code="balance_due",
                       details={"balance_due_cents": order.balance_due_cents})
    from app.modules.payments.service import in_flight_cents

    if in_flight_cents(ctx.db, order.id):
        raise Conflict("A card payment is still in progress", code="payment_in_progress")
    order.status, order.closed_at = OrderStatus.CLOSED, utcnow()
    if order.total_cents == 0 or order.paid_cents >= order.total_cents:
        order.payment_status = PaymentStatus.PAID
    audit(ctx, "order.closed", entity_type="order", entity_id=order.id, data={"total_cents": order.total_cents})
    return _commit(ctx, order)


class StaffOut(Schema):
    id: uuid.UUID
    name: str


@router.get("/pos/staff", response_model=list[StaffOut])
def pos_staff(ctx: Ctx = Depends(require_pos(P.POS_ACCESS))):
    """Staff who can take orders at this terminal's location (for order transfers). Names only."""
    loc = ctx.principal.location_id
    out = []
    for e in ctx.db.scalars(select(Employee).where(Employee.is_active.is_(True)).order_by(Employee.first_name)):
        perms = e.role.permissions or []
        if P.POS_ACCESS in perms and P.ORDERS_CREATE in perms and (e.role.all_locations or loc in e.location_ids):
            out.append(StaffOut(id=e.id, name=e.display_name or f"{e.first_name} {e.last_name}".strip()))
    return out
