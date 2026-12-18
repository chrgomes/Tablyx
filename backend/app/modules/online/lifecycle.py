"""Lifecycle of a customer order (web, phone, QR): payment -> received -> accepted -> kitchen -> handed over
/ delivered, or rejected / cancelled. The order itself is an ordinary order, so the POS, kitchen screens,
expo, pickup board, payments and reports treat it like any other."""
import uuid
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import record
from app.core.deps import utcnow
from app.core.errors import Conflict
from app.models import Delivery, Order, Storefront
from app.models.enums import (
    DeliveryProviderCode, DeliveryStatus, FulfillmentStatus, FulfillmentType, OnlineState, OrderItemStatus,
    OrderStatus, PaymentStatus,
)
from app.modules.customers import service as crm
from app.modules.kitchen import service as kitchen
from app.modules.kitchen.realtime import notify as live
from app.modules.online import notify, promos

OPEN_STATES = (OnlineState.RECEIVED, OnlineState.ACCEPTED)


def storefront(db: Session, location_id: uuid.UUID) -> Storefront | None:
    return db.get(Storefront, location_id)


def lead_minutes(sf: Storefront, fulfillment: FulfillmentType | str, prep_minutes: int | None = None) -> int:
    prep = sf.prep_minutes if prep_minutes is None else prep_minutes
    return prep + (sf.delivery_minutes if fulfillment in (FulfillmentType.DELIVERY, "delivery") else 0)


def _log(db: Session, order: Order, action: str, data: dict, employee_id: uuid.UUID | None = None,
         device_id: uuid.UUID | None = None) -> None:
    record(db, action, actor_employee_id=employee_id, actor_device_id=device_id, location_id=order.location_id,
           entity_type="order", entity_id=order.id, data={"order_number": order.order_number, **data})


def void_order(db: Session, order: Order, reason: str) -> None:
    from app.modules.orders.service import recalculate

    ts = utcnow()
    for i in order.items:
        if i.status != OrderItemStatus.VOIDED:
            i.status, i.voided_at, i.void_reason = OrderItemStatus.VOIDED, ts, reason
    order.status, order.voided_at, order.void_reason = OrderStatus.VOIDED, ts, reason
    order.fire_at = None
    recalculate(SimpleNamespace(db=db), order)
    kitchen.order_voided(db, order)


def close_if_settled(db: Session, order: Order) -> None:
    """Close a customer order once it is handed over / delivered and fully paid."""
    from app.modules.payments.service import in_flight_cents

    if order.status not in (OrderStatus.OPEN, OrderStatus.HELD) or order.balance_due_cents > 0:
        return
    if any(i.status == OrderItemStatus.PENDING for i in order.items) or in_flight_cents(db, order.id):
        return
    order.status, order.closed_at = OrderStatus.CLOSED, utcnow()
    if order.total_cents == 0:
        order.payment_status = PaymentStatus.PAID
    _log(db, order, "order.closed", {"total_cents": order.total_cents, "source": "online"})


# ---------- checkout -> restaurant ----------
def payment_succeeded(db: Session, order: Order) -> None:
    """Called by the payment service when a payment on a customer order succeeds."""
    if order.online_state == OnlineState.AWAITING_PAYMENT and order.balance_due_cents <= 0:
        submit(db, order)


def submit(db: Session, order: Order) -> None:
    """The order reaches the restaurant: paid online, or paying in store."""
    order.online_state, order.payment_expires_at = OnlineState.RECEIVED, None
    notify.enqueue(db, order, "confirmed")
    _log(db, order, "online_order.received", {"payment": order.payment_choice})
    sf = storefront(db, order.location_id)
    if sf is not None and sf.accept_mode.value == "auto":
        accept(db, order, sf, auto=True)
    live(db, order.location_id, "orders")


def accept(db: Session, order: Order, sf: Storefront, *, prep_minutes: int | None = None, auto: bool = False,
           employee_id: uuid.UUID | None = None, device_id: uuid.UUID | None = None) -> None:
    if order.online_state != OnlineState.RECEIVED:
        raise Conflict("Only new online orders can be accepted", code="not_pending")
    now = utcnow()
    lead = lead_minutes(sf, order.fulfillment_type, prep_minutes)
    if order.scheduled_for:
        order.promised_at = order.scheduled_for
        order.fire_at = max(now, order.scheduled_for - timedelta(minutes=lead))
    else:
        order.promised_at = now + timedelta(minutes=lead)
        order.fire_at = now
    order.online_state, order.accepted_at = OnlineState.ACCEPTED, now
    if order.fulfillment_type == FulfillmentType.DELIVERY:
        from app.modules.online import deliveries

        deliveries.ensure(db, order, sf)
    _log(db, order, "online_order.accepted", {"auto": auto, "fire_at": order.fire_at.isoformat()},
         employee_id, device_id)
    if not auto:
        notify.enqueue(db, order, "accepted")
    if order.fire_at <= now:
        fire(db, order)
    live(db, order.location_id, "orders")


def fire(db: Session, order: Order) -> None:
    """Send the order's items to the kitchen (now, or when its scheduled time comes)."""
    order.fire_at = None
    pending = [i for i in order.items if i.status == OrderItemStatus.PENDING]
    if not pending:
        return
    ts = utcnow()
    for i in pending:
        i.status, i.sent_at = OrderItemStatus.SENT, ts
    order.updated_at = ts
    kitchen.fire(db, order, pending)
    if order.fulfillment_type == FulfillmentType.DELIVERY:
        d = db.scalar(select(Delivery).where(Delivery.order_id == order.id))
        if d is not None and d.provider != DeliveryProviderCode.OWN:
            from app.modules.online import deliveries

            db.flush()
            deliveries.dispatch(db, d)  # the courier heads over while the food is prepared


def release_due(db: Session) -> int:
    """Scheduled orders whose kitchen time has come."""
    rows = db.scalars(select(Order).where(Order.online_state == OnlineState.ACCEPTED, Order.fire_at <= utcnow(),
                                          Order.status == OrderStatus.OPEN).with_for_update(skip_locked=True)).all()
    for o in rows:
        fire(db, o)
    return len(rows)


def reject(db: Session, order: Order, reason: str, *, employee_id: uuid.UUID | None = None,
           device_id: uuid.UUID | None = None) -> None:
    from app.modules.payments import service as payments

    if order.online_state not in OPEN_STATES:
        raise Conflict("This order cannot be rejected now", code="not_rejectable")
    if any(i.status == OrderItemStatus.SENT for i in order.items):
        raise Conflict("The kitchen already has this order; void it from the order screen instead",
                       code="already_in_kitchen")
    payments.cancel_online_payments(db, order, code="order_rejected")
    payments.refund_order_in_full(db, order, reason=f"Order rejected: {reason}")
    db.flush()
    _cancel_delivery(db, order)
    promos.release(db, order)
    crm.release(db, order, clear_discount=False)
    order.online_state, order.reject_reason = OnlineState.REJECTED, reason
    if order.paid_cents == 0:
        void_order(db, order, f"Rejected: {reason}")
    else:  # a refund is still on its way: keep the order open for the POS to settle
        order.fire_at = None
    notify.enqueue(db, order, "rejected", extra=reason)
    _log(db, order, "online_order.rejected", {"reason": reason}, employee_id, device_id)
    live(db, order.location_id, "orders")


def cancel(db: Session, order: Order, *, reason: str, by_customer: bool) -> None:
    """Unpaid orders only: an abandoned online payment, or the customer cancelling before acceptance."""
    from app.modules.payments import service as payments

    payments.cancel_online_payments(db, order, code="order_canceled")
    db.flush()
    if order.paid_cents > 0:
        raise Conflict("This order has been paid; call the restaurant to cancel it", code="order_paid")
    promos.release(db, order)
    crm.release(db, order, clear_discount=False)
    _cancel_delivery(db, order)
    order.online_state = OnlineState.CANCELED
    void_order(db, order, reason)
    if by_customer:
        notify.enqueue(db, order, "canceled")
    _log(db, order, "online_order.canceled", {"reason": reason, "by_customer": by_customer})
    live(db, order.location_id, "orders")


def expire_unpaid(db: Session) -> int:
    rows = db.scalars(select(Order).where(Order.online_state == OnlineState.AWAITING_PAYMENT,
                                          Order.payment_expires_at <= utcnow())
                      .with_for_update(skip_locked=True)).all()
    n = 0
    for o in rows:
        try:
            cancel(db, o, reason="Online payment not completed", by_customer=False)
            n += 1
        except Conflict:
            # The payment succeeded at the last moment: the provider is authoritative.
            payment_succeeded(db, o)
    return n


def _cancel_delivery(db: Session, order: Order) -> None:
    d = db.scalar(select(Delivery).where(Delivery.order_id == order.id))
    if d is None or d.status in (DeliveryStatus.DELIVERED, DeliveryStatus.CANCELED):
        return
    from app.modules.online import deliveries

    deliveries.cancel(db, d)


# ---------- kitchen hooks ----------
def kitchen_changed(db: Session, order: Order, before: FulfillmentStatus) -> None:
    """Called by the kitchen module when an order's fulfillment status changes."""
    if order.online_state is None:
        return
    if order.fulfillment_status == FulfillmentStatus.READY and before == FulfillmentStatus.IN_KITCHEN:
        notify.enqueue(db, order, "ready")


def handed_over(db: Session, order: Order, *, device_id: uuid.UUID | None = None) -> None:
    """Staff tapped Picked up / Served (POS or expo). For delivery orders: given to the driver / courier."""
    if order.online_state is None:
        return
    if order.fulfillment_type == FulfillmentType.DELIVERY:
        d = db.scalar(select(Delivery).where(Delivery.order_id == order.id))
        if d is not None and d.provider == DeliveryProviderCode.OWN and d.status == DeliveryStatus.PENDING:
            from app.modules.online import deliveries

            deliveries.set_status(db, d, DeliveryStatus.PICKED_UP)
        return
    close_if_settled(db, order)
