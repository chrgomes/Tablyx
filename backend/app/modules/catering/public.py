"""Customer side of catering: the request form on the ordering page (/order/<slug>/catering) and the private
quote page (/catering/<token>) where the customer views, downloads, accepts, pays and cancels. The token is
resolved to its tenant by a narrow database function; everything after runs under row-level security."""
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import get_db, set_tenant
from app.core.deps import client_ip, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.core.ratelimit import RateLimiter
from app.core.security import sha256_hex
from app.models import CateringEvent, CateringPackage, Order, Payment
from app.models.catering import DIETARY_TAGS
from app.models.enums import CateringPricing, CateringStatus, OrderStatus, PaymentMethod
from app.modules.catering import service as svc
from app.modules.catering.schemas import (
    CancelPreviewOut,
    CateringRequestIn,
    CateringRequestOut,
    LineIn,
    PayIn,
    PaymentStartOut,
    PolicyTier,
    PublicCateringOut,
    PublicEventOut,
    PublicPackageOut,
    QuoteAcceptIn,
    ReasonIn,
)
from app.modules.kitchen.realtime import notify as live
from app.modules.online.public import Store, _ctx, _store
from app.modules.payments import service as payments
from app.modules.payments.gateway import get_provider

router = APIRouter(prefix="/public", tags=["catering (customer)"])
request_limiter = RateLimiter(limit=5, window_seconds=3600)
action_limiter = RateLimiter(limit=30, window_seconds=600)


# ======================= request form =======================
def _catering_store(db: Session, slug: str) -> Store:
    store = _store(db, slug, ordering=False, feature="catering")
    s = svc.settings_for(db, store.location.id)
    if not s.enabled:
        raise NotFound("This restaurant does not offer catering online", code="catering_unavailable")
    return store


def _packages(db: Session, restaurant_id: uuid.UUID) -> list[CateringPackage]:
    return list(db.scalars(select(CateringPackage).where(CateringPackage.restaurant_id == restaurant_id,
                                                         CateringPackage.is_active.is_(True))
                           .order_by(CateringPackage.sort_order, CateringPackage.name)))


def _include(p: CateringPackage, i) -> str:  # noqa: ANN001
    return (f"{i.quantity.normalize():f} × " if p.pricing == CateringPricing.PER_PACKAGE else "") + i.name


@router.get("/stores/{slug}/catering", response_model=PublicCateringOut)
def catering_info(slug: str, db: Session = Depends(get_db)):
    store = _catering_store(db, slug)
    s = svc.settings_for(db, store.location.id)
    out = PublicCateringOut(
        store_name=store.name, accepting=s.accept_requests, min_notice_hours=s.min_notice_hours,
        max_days_ahead=s.max_days_ahead, min_guests=s.min_guests, deposit_percent=s.deposit_percent,
        delivery_enabled=s.delivery_enabled, delivery_fee_cents=s.delivery_fee_cents,
        policy=[PolicyTier(**t) for t in s.cancellation_policy], terms=s.terms, dietary_tags=list(DIETARY_TAGS),
        packages=[PublicPackageOut(id=p.id, name=p.name, description=p.description, pricing=p.pricing,
                                   price_cents=p.price_cents, serves=p.serves, min_quantity=p.min_quantity,
                                   dietary_tags=p.dietary_tags or [], image_url=p.image_url,
                                   includes=[_include(p, i) for i in p.items])
                  for p in _packages(db, store.restaurant.id)])
    db.commit()
    return out


@router.post("/stores/{slug}/catering/requests", response_model=CateringRequestOut, status_code=201)
def request_catering(slug: str, body: CateringRequestIn, request: Request, response: Response,
                     db: Session = Depends(get_db)):
    store = _catering_store(db, slug)
    loc = store.location
    s = svc.settings_for(db, loc.id)
    key = f"catering:{body.client_request_id}"
    existing = db.scalar(select(Order).where(Order.client_order_id == key))
    if existing is not None:  # a retried submit
        event = db.scalar(select(CateringEvent).where(CateringEvent.order_id == existing.id))
        response.status_code = 200
        return _request_out(event, existing)
    request_limiter.hit(client_ip(request) or "?")
    if not s.accept_requests:
        raise Conflict("This restaurant is not taking catering requests online right now; please call",
                       code="requests_closed")
    if body.guest_count < s.min_guests:
        raise AppError(f"Catering is for {s.min_guests} guests or more", code="below_min_guests")
    svc.check_window(body.event_at, s)
    if body.fulfillment == "delivery" and not s.delivery_enabled:
        raise AppError("This restaurant does not deliver catering", code="delivery_unavailable")
    lines = [LineIn(kind="package", package_id=p.package_id, quantity=p.quantity, notes=p.notes)
             for p in body.packages]
    ctx = _ctx(store, request)
    notes = f"Customer's message: {body.message}" if body.message else None
    event, order = svc.create(ctx, loc.id, body, source="online", lines=lines, internal_notes=None,
                              client_order_id=key)
    if body.message:
        event.event_instructions = "\n\n".join(x for x in (event.event_instructions, notes) if x)[:4000]
    svc.queue_email(db, event, order, "request")
    svc.notify_restaurant(db, event, order)
    db.commit()
    live(db, loc.id, "catering")
    return _request_out(event, order)


def _request_out(event: CateringEvent, order: Order) -> CateringRequestOut:
    return CateringRequestOut(order_number=order.order_number, token=svc.token_for(event.id),
                              url=svc.customer_url(event.id))


# ======================= the customer's page =======================
def _resolve(db: Session, token: str, *, lock: bool = False) -> tuple[CateringEvent, Order]:
    h = sha256_hex(token[:64])
    tid = db.execute(text("SELECT catering_resolve(:h)"), {"h": h}).scalar()
    if tid is None:
        raise NotFound("Catering order not found", code="catering_not_found")
    set_tenant(db, tid)
    eid = db.scalar(select(CateringEvent.id).where(CateringEvent.token_hash == h))
    if eid is None:
        raise NotFound("Catering order not found", code="catering_not_found")
    return svc.load(db, eid, lock=lock)


def _can_cancel(event: CateringEvent, order: Order) -> bool:
    return event.status in svc.OPEN_STATUSES and order.status == OrderStatus.OPEN and event.event_at > utcnow()


def _public_out(db: Session, event: CateringEvent, order: Order) -> PublicEventOut:
    db.flush()
    db.refresh(order)
    info = svc.store_info(db, event.location_id)
    data = svc.common_out(db, event, order)
    pay_online = payments.online_payment_config(db, event.location_id) is not None
    can_pay = (event.status in (CateringStatus.ACCEPTED, CateringStatus.CONFIRMED)
               and order.status == OrderStatus.OPEN and order.balance_due_cents > 0)
    return PublicEventOut(
        **data, store_name=info["name"], store_phone=info["phone"], store_address=info["address"],
        brand_color=info["brand_color"], logo_url=info["logo_url"], timezone=info["timezone"],
        can_accept=event.status == CateringStatus.QUOTED and not _expired(event),
        can_pay=can_pay, can_cancel=_can_cancel(event, order), pay_online=pay_online)


def _expired(event: CateringEvent) -> bool:
    return bool(event.quote_expires_at and event.quote_expires_at < utcnow())


@router.get("/catering/{token}", response_model=PublicEventOut)
def view(token: str, db: Session = Depends(get_db)):
    event, order = _resolve(db, token)
    if event.status == CateringStatus.DRAFT and event.source != "online":
        raise NotFound("Catering order not found", code="catering_not_found")  # staff drafts stay private
    # Without webhooks (or before one arrives), ask the provider: the customer is waiting on this page.
    p = db.scalar(select(Payment).where(Payment.order_id == order.id, Payment.state.in_(payments.IN_FLIGHT),
                                        Payment.method == PaymentMethod.CARD_ONLINE))
    provider = get_provider()
    if provider is not None and p is not None and p.provider_ref and \
            (p.synced_at is None or utcnow() - p.synced_at > timedelta(seconds=3)):
        payments.sync_payment(payments.Actor(db, source="customer"), p, provider)
        db.commit()
        event, order = _resolve(db, token)
    out = _public_out(db, event, order)
    db.commit()
    return out


@router.get("/catering/{token}/document.pdf")
def document(token: str, db: Session = Depends(get_db)):
    event, order = _resolve(db, token)
    if event.status == CateringStatus.DRAFT:
        raise NotFound("The quote is not ready yet", code="quote_not_ready")
    body, name = svc.document(db, event, order)
    db.commit()
    return Response(body, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})


@router.post("/catering/{token}/accept", response_model=PublicEventOut)
def accept(token: str, body: QuoteAcceptIn, request: Request, db: Session = Depends(get_db)):
    action_limiter.hit(client_ip(request) or "?")
    if not body.agree:
        raise AppError("Please agree to the quote and the cancellation policy", code="agreement_required")
    event, order = _resolve(db, token, lock=True)
    svc.accept(db, event, order, by=body.name.strip())
    out = _public_out(db, event, order)
    db.commit()
    live(db, event.location_id, "catering")
    return out


@router.post("/catering/{token}/pay", response_model=PaymentStartOut)
def pay(token: str, body: PayIn, request: Request, db: Session = Depends(get_db)):
    """Start an online card payment for the deposit or the balance (the customer accepts first, or the payment
    accepts the quote: paying the deposit is agreeing to it)."""
    action_limiter.hit(client_ip(request) or "?")
    event, order = _resolve(db, token, lock=True)
    if order.status != OrderStatus.OPEN or event.status not in (
            CateringStatus.QUOTED, CateringStatus.ACCEPTED, CateringStatus.CONFIRMED):
        raise Conflict("This order cannot be paid now", code="not_payable")
    if event.status == CateringStatus.QUOTED:
        raise Conflict("Accept the quote first", code="accept_first")
    cfg = payments.online_payment_config(db, order.location_id)
    if cfg is None:
        raise AppError("Online payment is not available; please contact the restaurant",
                       code="online_payments_unavailable")
    in_flight = payments.in_flight_cents(db, order.id)
    balance = order.balance_due_cents - in_flight
    amount = min(svc.deposit_due(event, order) - in_flight, balance) if body.what == "deposit" else balance
    pending = db.scalar(select(Payment).where(Payment.order_id == order.id, Payment.method == PaymentMethod.CARD_ONLINE,
                                              Payment.state.in_(payments.IN_FLIGHT)))
    label = f"Catering #{order.order_number} {body.what}"
    if pending is not None:  # resume the payment already started
        payment, secret = payments.create_online_payment(db, order, amount_cents=0, tip_cents=0,
                                                         key=pending.idempotency_key, receipt_email=event.contact_email,
                                                         label=label)
    else:
        if amount <= 0:
            raise Conflict("Nothing is due", code="nothing_due")
        payment, secret = payments.create_online_payment(
            db, order, amount_cents=amount, tip_cents=0, key=f"catering:{event.id}:{order.paid_cents}:{amount}",
            receipt_email=event.contact_email, label=label)
    if not secret:
        raise AppError("The payment could not be started; try again", code="payment_not_started")
    db.commit()
    return PaymentStartOut(client_secret=secret, publishable_key=cfg["publishable_key"], account=cfg["account"],
                           amount_cents=payment.charged_cents)


@router.get("/catering/{token}/cancel-preview", response_model=CancelPreviewOut)
def cancel_preview(token: str, db: Session = Depends(get_db)):
    event, order = _resolve(db, token)
    if not _can_cancel(event, order):
        raise Conflict("This order can no longer be cancelled online; please call the restaurant",
                       code="not_cancelable")
    return svc.cancel_preview(db, event, order)


@router.post("/catering/{token}/cancel", response_model=PublicEventOut)
def cancel(token: str, body: ReasonIn, request: Request, db: Session = Depends(get_db)):
    action_limiter.hit(client_ip(request) or "?")
    event, order = _resolve(db, token, lock=True)
    if not _can_cancel(event, order):
        raise Conflict("This order can no longer be cancelled online; please call the restaurant",
                       code="not_cancelable")
    svc.cancel(db, event, order, body.reason, by="customer")
    out = _public_out(db, event, order)
    db.commit()
    live(db, event.location_id, "catering")
    return out
