"""What customers see of their order (tracking page, account history, QR table bill)."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Delivery, Location, Order, Restaurant, Storefront
from app.models.enums import (
    DeliveryStatus, FulfillmentStatus, FulfillmentType, OnlineState, OrderItemStatus, OrderStatus,
)
from app.modules.online.schemas import TrackDeliveryOut, TrackItemOut, TrackOut


def items_out(order: Order) -> list[TrackItemOut]:
    return [TrackItemOut(name=i.name, variant_name=i.variant_name, quantity=i.quantity, notes=i.notes,
                         modifiers=[m.name for m in i.modifiers], line_total_cents=i.line_total_cents)
            for i in order.items if i.status != OrderItemStatus.VOIDED]


def stage(order: Order, delivery: Delivery | None) -> str:
    s = order.online_state
    if s == OnlineState.AWAITING_PAYMENT:
        return "payment"
    if s in (OnlineState.REJECTED, OnlineState.CANCELED):
        return s.value
    if order.status == OrderStatus.VOIDED:
        return "canceled"
    if s == OnlineState.RECEIVED:
        return "received"
    if order.fulfillment_type == FulfillmentType.DELIVERY and delivery is not None:
        if delivery.status == DeliveryStatus.DELIVERED:
            return "completed"
        if delivery.status == DeliveryStatus.PICKED_UP:
            return "out_for_delivery"
    if order.fulfillment_status == FulfillmentStatus.PICKED_UP:
        return "out_for_delivery" if order.fulfillment_type == FulfillmentType.DELIVERY else "completed"
    if order.fulfillment_status == FulfillmentStatus.READY:
        return "ready"
    if order.fulfillment_status == FulfillmentStatus.IN_KITCHEN:
        return "preparing"
    return "accepted"


def _pickup(db: Session, order: Order, loc: Location) -> str | None:
    from app.modules.stops.service import pickup_address

    return pickup_address(db, order, loc) if order.fulfillment_type == FulfillmentType.PICKUP else None


def track_out(db: Session, order: Order) -> TrackOut:
    sf = db.get(Storefront, order.location_id)
    loc = db.get(Location, order.location_id)
    name = (sf.display_name if sf else None) or db.get(Restaurant, loc.restaurant_id).name
    d = db.scalar(select(Delivery).where(Delivery.order_id == order.id))
    st = stage(order, d)
    return TrackOut(
        order_number=order.order_number, store_slug=sf.slug if sf else "", store_name=name, store_phone=loc.phone,
        fulfillment_type=order.fulfillment_type, online_state=order.online_state, status=order.status, stage=st,
        payment_status=order.payment_status, payment_choice=order.payment_choice,
        fulfillment_status=order.fulfillment_status, scheduled_for=order.scheduled_for,
        promised_at=order.promised_at, ready_at=order.ready_at, customer_name=order.customer_name,
        delivery_address=order.delivery_address, pickup_address=_pickup(db, order, loc),
        reject_reason=order.reject_reason, items=items_out(order),
        subtotal_cents=order.subtotal_cents, discount_cents=order.discount_cents,
        delivery_fee_cents=order.delivery_fee_cents, tax_cents=order.tax_cents, tip_cents=order.tip_cents,
        total_cents=order.total_cents, paid_cents=order.paid_cents, balance_due_cents=order.balance_due_cents,
        delivery=TrackDeliveryOut(provider=d.provider, status=d.status, tracking_url=d.tracking_url,
                                  courier_name=d.courier_name, dropoff_eta=d.dropoff_eta) if d else None,
        created_at=order.created_at, can_cancel=st in ("payment", "received") and order.paid_cents == 0,
        can_pay=st == "payment")
