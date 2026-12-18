"""Delivery orders: the restaurant's own drivers, or a courier from Uber Direct / DoorDash Drive requested
when the order goes to the kitchen and followed by webhooks plus a polling fallback."""
import logging
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.audit import record
from app.core.deps import utcnow
from app.core.errors import AppError, Conflict
from app.models import Delivery, DeliveryIntegration, Location, Order, Restaurant, Storefront
from app.models.enums import DeliveryProviderCode, DeliveryStatus, OnlineState, OrderItemStatus, OrderStatus
from app.modules.kitchen.realtime import notify as live
from app.modules.online import notify
from app.modules.online.couriers import Address, CourierError, CourierInfo, CourierProvider, CourierRequest, make

log = logging.getLogger(__name__)
ACTIVE = (DeliveryStatus.REQUESTED, DeliveryStatus.ASSIGNED, DeliveryStatus.PICKED_UP)
FINAL = (DeliveryStatus.DELIVERED, DeliveryStatus.CANCELED)
MAX_ATTEMPTS = 5


def integration(db: Session, location_id: uuid.UUID, code: DeliveryProviderCode) -> DeliveryIntegration | None:
    return db.scalar(select(DeliveryIntegration).where(DeliveryIntegration.location_id == location_id,
                                                       DeliveryIntegration.provider == code))


def courier_for(integ: DeliveryIntegration) -> CourierProvider:
    return make(integ.provider, crypto.decrypt_json(integ.credentials_enc), sandbox=integ.sandbox)


def ensure(db: Session, order: Order, sf: Storefront) -> Delivery:
    d = db.scalar(select(Delivery).where(Delivery.order_id == order.id))
    if d is None:
        integ = integration(db, order.location_id, sf.delivery_provider) if sf.delivery_provider != \
            DeliveryProviderCode.OWN else None
        d = Delivery(order_id=order.id, location_id=order.location_id, provider=sf.delivery_provider,
                     integration_id=integ.id if integ else None, status=DeliveryStatus.PENDING,
                     external_id=f"tablyx-{order.id}")
        db.add(d)
        db.flush()
    return d


def _request(db: Session, d: Delivery, order: Order, integ: DeliveryIntegration) -> CourierRequest:
    loc = db.get(Location, order.location_id)
    sf = db.get(Storefront, order.location_id)
    name = (sf.display_name if sf else None) or db.get(Restaurant, loc.restaurant_id).name
    if not (loc.address_line1 and loc.city and loc.postal_code and loc.phone):
        raise AppError("The location needs a full address and phone number for courier pickups",
                       code="location_incomplete")
    a = order.delivery_address or {}
    ready = order.promised_at - timedelta(minutes=sf.delivery_minutes) if (sf and order.promised_at) else None
    return CourierRequest(
        external_id=d.external_id, pickup_name=name,
        pickup_address=Address(loc.address_line1, loc.city, loc.province, loc.postal_code, loc.address_line2),
        pickup_phone=loc.phone, pickup_instructions=integ.pickup_instructions or f"Order #{order.order_number}",
        dropoff_name=order.customer_name or "Customer",
        dropoff_address=Address(a.get("line1", ""), a.get("city", ""), a.get("province", ""),
                                a.get("postal_code", ""), a.get("line2")),
        dropoff_phone=order.customer_phone or "", dropoff_instructions=a.get("instructions"),
        items=[(i.name, i.quantity) for i in order.items if i.status != OrderItemStatus.VOIDED],
        order_value_cents=order.subtotal_cents - order.discount_cents,
        pickup_ready_at=ready if ready and ready > utcnow() else None)


def dispatch(db: Session, d: Delivery) -> None:
    """Request a courier for an order that is in the kitchen."""
    if d.provider == DeliveryProviderCode.OWN or d.status not in (DeliveryStatus.PENDING, DeliveryStatus.FAILED):
        return
    order = db.get(Order, d.order_id)
    if order.online_state != OnlineState.ACCEPTED or order.fire_at is not None or order.status != OrderStatus.OPEN:
        return  # not in the kitchen yet
    integ = db.get(DeliveryIntegration, d.integration_id) if d.integration_id else \
        integration(db, d.location_id, d.provider)
    d.attempts += 1
    d.synced_at = utcnow()
    if integ is None or not integ.is_active:
        _fail(db, d, "The courier service is not set up for this location")
        return
    d.integration_id = integ.id
    try:
        info = courier_for(integ).create(_request(db, d, order, integ))
    except (CourierError, AppError) as e:
        retry = isinstance(e, CourierError) and e.retryable and d.attempts < MAX_ATTEMPTS
        if retry:
            d.failure_reason = e.message[:300]
        else:
            _fail(db, d, getattr(e, "message", str(e)))
        return
    d.provider_ref = info.provider_ref or d.external_id
    _apply(db, d, info)
    record(db, "delivery.requested", location_id=d.location_id, entity_type="order", entity_id=order.id,
           data={"provider": d.provider.value, "provider_ref": d.provider_ref})


def _fail(db: Session, d: Delivery, reason: str) -> None:
    d.status, d.failure_reason = DeliveryStatus.FAILED, reason[:300]
    d.attempts = max(d.attempts, MAX_ATTEMPTS)  # stops automatic retries; staff retry from the POS
    live(db, d.location_id, "orders")


def sync(db: Session, d: Delivery) -> None:
    if d.provider == DeliveryProviderCode.OWN or not d.provider_ref or d.status in FINAL:
        return
    integ = db.get(DeliveryIntegration, d.integration_id) if d.integration_id else None
    if integ is None:
        return
    d.synced_at = utcnow()
    try:
        info = courier_for(integ).get(d.provider_ref, d.external_id)
    except (CourierError, AppError) as e:
        d.failure_reason = getattr(e, "message", str(e))[:300]
        return
    _apply(db, d, info)


def _apply(db: Session, d: Delivery, info: CourierInfo) -> None:
    before = d.status
    d.provider_status, d.synced_at = info.provider_status, utcnow()
    for k in ("fee_cents", "tracking_url", "courier_name", "courier_phone", "pickup_eta", "dropoff_eta"):
        v = getattr(info, k)
        if v is not None:
            setattr(d, k, v)
    if before in FINAL:
        return
    set_status(db, d, info.status)


def set_status(db: Session, d: Delivery, status: DeliveryStatus) -> None:
    before = d.status
    if status == before:
        return
    d.status = status
    order = db.get(Order, d.order_id)
    now = utcnow()
    if status == DeliveryStatus.PICKED_UP:
        d.picked_up_at = d.picked_up_at or now
        if order.picked_up_at is None:  # it has left the restaurant
            from app.models.enums import FulfillmentStatus

            order.picked_up_at = now
            order.fulfillment_status = FulfillmentStatus.PICKED_UP
        notify.enqueue(db, order, "out_for_delivery")
    elif status == DeliveryStatus.DELIVERED:
        d.delivered_at = now
        notify.enqueue(db, order, "delivered")
        from app.modules.online.lifecycle import close_if_settled

        close_if_settled(db, order)
    elif status in (DeliveryStatus.CANCELED, DeliveryStatus.FAILED) and before in ACTIVE:
        d.failure_reason = d.failure_reason or f"The courier service reported: {d.provider_status or status.value}"
    record(db, "delivery.status", location_id=d.location_id, entity_type="order", entity_id=order.id,
           data={"from": before.value, "to": status.value, "provider": d.provider.value})
    live(db, d.location_id, "orders")


def cancel(db: Session, d: Delivery) -> None:
    if d.status in FINAL:
        return
    if d.status == DeliveryStatus.PICKED_UP:
        raise Conflict("The courier already has the order", code="delivery_picked_up")
    if d.provider != DeliveryProviderCode.OWN and d.provider_ref and d.status in ACTIVE:
        integ = db.get(DeliveryIntegration, d.integration_id) if d.integration_id else None
        if integ is not None:
            try:
                courier_for(integ).cancel(d.provider_ref, d.external_id)
            except (CourierError, AppError) as e:
                raise Conflict(f"The courier service did not cancel: {getattr(e, 'message', e)}",
                               code="delivery_cancel_failed") from e
    set_status(db, d, DeliveryStatus.CANCELED)


def switch_to_own(db: Session, d: Delivery) -> None:
    """Staff deliver it themselves after a courier request failed or was cancelled."""
    if d.status not in (DeliveryStatus.FAILED, DeliveryStatus.CANCELED, DeliveryStatus.PENDING):
        raise Conflict("Cancel the courier first", code="delivery_active")
    d.provider, d.integration_id, d.provider_ref, d.failure_reason = DeliveryProviderCode.OWN, None, None, None
    d.status = DeliveryStatus.PENDING
    live(db, d.location_id, "orders")


def retry(db: Session, d: Delivery) -> None:
    if d.status not in (DeliveryStatus.FAILED, DeliveryStatus.CANCELED):
        raise Conflict("The courier request is still active", code="delivery_active")
    d.status, d.attempts, d.failure_reason, d.provider_ref = DeliveryStatus.PENDING, 0, None, None
    d.external_id = f"tablyx-{d.order_id}-{uuid.uuid4().hex[:6]}"  # providers refuse a reused external id
    dispatch(db, d)


def due(db: Session) -> int:
    """Background: request couriers for orders now in the kitchen, and follow active deliveries."""
    rows = db.scalars(select(Delivery).where(
        Delivery.provider != DeliveryProviderCode.OWN, Delivery.attempts < MAX_ATTEMPTS,
        Delivery.status.in_((DeliveryStatus.PENDING, *ACTIVE)),
        (Delivery.synced_at.is_(None)) | (Delivery.synced_at < utcnow() - timedelta(minutes=2)))
        .with_for_update(skip_locked=True)).all()
    for d in rows:
        try:
            if d.status == DeliveryStatus.PENDING:
                dispatch(db, d)
            else:
                sync(db, d)
        except Exception:  # noqa: BLE001
            log.exception("delivery %s", d.id)
            d.synced_at = utcnow()
    return len(rows)
