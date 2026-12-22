"""Customer-facing API: the ordering portal (/order/<slug>), order tracking links, customer accounts and
QR-code table ordering (/t/<token>). No staff session: a public identifier (store slug, tracking token,
table code) is resolved to its tenant by a narrow database function, and everything after that runs under
the tenant's row-level security like any other request."""
import uuid
from dataclasses import dataclass
from datetime import UTC, timedelta
from zoneinfo import ZoneInfo

import jwt
from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db, set_tenant
from app.core.deps import Ctx, Principal, client_ip, utcnow
from app.core.errors import AppError, Conflict, NotFound, Unauthorized
from app.core.ratelimit import RateLimiter
from app.core.security import create_jwt, decode_jwt
from app.models import (
    AssistanceRequest,
    Customer,
    DiningTable,
    Location,
    Order,
    Payment,
    Restaurant,
    Storefront,
    TableSession,
    Tenant,
)
from app.models.enums import (
    AssistanceStatus,
    DeliveryProviderCode,
    FulfillmentType,
    OnlineState,
    OrderChannel,
    OrderItemStatus,
    OrderStatus,
    PaymentMethod,
    PaymentState,
    QrOrderMode,
    TableSessionStatus,
    TenantStatus,
)
from app.modules.kitchen import service as kitchen
from app.modules.kitchen.realtime import notify as live
from app.modules.menu.catalog import location_menu, offered_product_ids, selling
from app.modules.online import customers as accounts
from app.modules.online import hours as hrs
from app.modules.online import lifecycle, promos
from app.modules.online.schemas import (
    AssistIn,
    CartItemIn,
    CheckoutIn,
    CheckoutOut,
    CustomerLoginIn,
    CustomerOut,
    CustomerPatch,
    CustomerRegisterIn,
    CustomerTokenOut,
    HistoryOrderOut,
    PaymentStartOut,
    PublicStoreOut,
    QuoteIn,
    QuoteLineOut,
    QuoteOut,
    SlotsOut,
    TableItemsIn,
    TableOrderOut,
    TableOut,
    TablePayIn,
    TableSessionOut,
    TimeSlotDay,
    TrackOut,
)
from app.modules.online.tokens import tracking_hash, tracking_token
from app.modules.online.views import items_out, stage, track_out
from app.modules.orders import service as orders
from app.modules.orders.schemas import ItemIn, ItemModifierIn
from app.modules.payments import service as payments
from app.modules.payments.gateway import get_provider
from app.modules.platform import billing
from app.modules.platform.entitlements import features_of
from app.modules.stops import service as stops

router = APIRouter(prefix="/public", tags=["customer portal"])
checkout_limiter = RateLimiter(limit=20, window_seconds=600)
table_limiter = RateLimiter(limit=60, window_seconds=600)
register_limiter = RateLimiter(limit=5, window_seconds=600)
SESSION_HOURS = 12


# ======================= resolving public identifiers =======================
@dataclass
class Store:
    db: Session
    sf: Storefront
    location: Location
    restaurant: Restaurant
    read_only: bool = False  # the account is read-only (8b): no new orders

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.location.timezone)

    @property
    def name(self) -> str:
        return self.sf.display_name or self.restaurant.name


def _store(db: Session, slug: str, *, ordering: bool = True, feature: str = "online_ordering") -> Store:
    row = db.execute(text("SELECT tenant_id, location_id FROM storefront_resolve(:s)"), {"s": slug[:80]}).first()
    if row is None:
        raise NotFound("Restaurant not found", code="store_not_found")
    set_tenant(db, row.tenant_id)
    tenant = db.get(Tenant, row.tenant_id)
    if tenant is None or tenant.status in (TenantStatus.SUSPENDED, TenantStatus.CANCELLED) \
            or feature not in features_of(db, tenant):  # the plan must include it (Phase 8)
        raise NotFound("This restaurant is not taking online orders", code="store_not_found")
    sf = db.get(Storefront, row.location_id)
    loc = db.get(Location, row.location_id)
    if sf is None or loc is None or not loc.is_active or (ordering and not sf.enabled):
        raise NotFound("This restaurant is not taking online orders", code="store_not_found")
    return Store(db, sf, loc, db.get(Restaurant, loc.restaurant_id), read_only=billing.is_read_only(db, tenant.id))


def store_dep(slug: str, db: Session = Depends(get_db)) -> Store:
    return _store(db, slug)


def _ctx(store: Store, request: Request | None) -> Ctx:
    """A request context for code shared with the POS (pricing, order lines). No staff, no permissions."""
    p = Principal(tenant_id=store.location.tenant_id, employee_id=None, scope="customer", permissions=frozenset(),
                  all_locations=False, location_ids=frozenset({store.location.id}), location_id=store.location.id)
    return Ctx(db=store.db, principal=p, ip=client_ip(request) if request else None)


def _optional_customer(store: Store, authorization: str | None) -> Customer | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return accounts.from_token(store.db, token, store.location.tenant_id)


def _customer(store: Store, authorization: str | None) -> Customer:
    c = _optional_customer(store, authorization)
    if c is None:
        raise Unauthorized("Please sign in", code="customer_session_invalid")
    return c


# ======================= store, menu, times =======================
def accepting(sf: Storefront) -> bool:
    return sf.enabled and not (sf.paused_until and sf.paused_until > utcnow())


def _stop_windows(store: Store) -> list | None:
    return stops.windows(store.db, store.location, utcnow(), store.sf.days_ahead)


def store_out(store: Store) -> PublicStoreOut:
    sf, loc = store.sf, store.location
    now = utcnow()
    wins = _stop_windows(store)
    plan = stops.upcoming(store.db, loc.id, now) if wins is not None else []
    cur = next((s for s in plan if s.starts_at <= now), None)
    pay = payments.online_payment_config(store.db, loc.id) if sf.pay_online else None
    tips = payments.location_settings(store.db, loc.id)
    address = ", ".join(x for x in (loc.address_line1, loc.address_line2, loc.city, loc.province, loc.postal_code) if x)
    return PublicStoreOut(
        slug=sf.slug, name=store.name, restaurant_name=store.restaurant.name, description=sf.description,
        brand_color=sf.brand_color, logo_url=sf.logo_url, hero_image_url=sf.hero_image_url, address=address,
        phone=loc.phone, timezone=loc.timezone, hours=sf.hours, is_open=hrs.is_open(sf.hours, store.tz, now, wins),
        accepting_orders=accepting(sf) and not store.read_only, paused_until=sf.paused_until,
        pickup_enabled=sf.pickup_enabled,
        delivery_enabled=sf.delivery_enabled, delivery_fee_cents=sf.delivery_fee_cents,
        delivery_min_subtotal_cents=sf.delivery_min_subtotal_cents,
        delivery_postal_prefixes=sf.delivery_postal_prefixes, prep_minutes=sf.prep_minutes,
        delivery_minutes=sf.delivery_minutes,
        courier_delivery=sf.delivery_provider != DeliveryProviderCode.OWN, pay_online=pay is not None,
        pay_in_store=sf.pay_in_store,
        tips_online=sf.tips_online and tips.tips_enabled, tip_percentages=tips.tip_percentages or [],
        stripe=pay, stops_mode=wins is not None, current_stop=stops.public_out(cur) if cur else None,
        upcoming_stops=[stops.public_out(s) for s in plan if s is not cur],
        pickup_address=(", ".join(x for x in (cur.place_name, cur.address) if x) if cur else None)
        if wins is not None else address)


@router.get("/stores/{slug}", response_model=PublicStoreOut)
def get_store(store: Store = Depends(store_dep)):
    return store_out(store)


@router.get("/stores/{slug}/menu")
def get_menu(stop_id: uuid.UUID | None = None, store: Store = Depends(store_dep)):
    # a truck: the menu and prices of the stop ordered for (default: the current or next stop)
    menu = location_menu(store.db, store.location.id, ahead=True, stop_id=stop_id)
    for p in menu["products"]:  # internal fields stay internal
        p.pop("sku", None)
    return menu


def _slots(store: Store, fulfillment: str, stop_id: uuid.UUID | None = None) -> hrs.Slots:
    sf = store.sf
    wins = _stop_windows(store)  # a truck takes orders for its stops only
    if wins is not None and stop_id is not None:  # ...and for one stop, when the customer chose it
        stop = stops.selling_stop(store.db, store.location.id, stop_id=stop_id)
        wins = [(stop.starts_at, stop.ends_at)] if stop else []
    return hrs.slots(sf.hours, store.tz, utcnow(), lead_minutes=lifecycle.lead_minutes(sf, fulfillment),
                     slot_minutes=sf.slot_minutes, days_ahead=sf.days_ahead, closed_until=sf.paused_until,
                     stops=wins)


@router.get("/stores/{slug}/slots", response_model=SlotsOut)
def get_slots(fulfillment: str = "pickup", stop_id: uuid.UUID | None = None, store: Store = Depends(store_dep)):
    if fulfillment not in ("pickup", "delivery"):
        raise AppError("Unknown fulfillment", code="validation_error")
    s = _slots(store, fulfillment, stop_id)
    full = _full_slots(store) if store.sf.max_orders_per_slot else set()
    return SlotsOut(asap=s.asap if accepting(store.sf) and not store.read_only else None,
                    days=[TimeSlotDay(date=d.isoformat(), times=[t for t in ts if t not in full]) for d, ts in s.days])


def _full_slots(store: Store) -> set:
    rows = store.db.execute(
        select(Order.scheduled_for, func.count()).where(
            Order.location_id == store.location.id, Order.scheduled_for >= utcnow(),
            Order.online_state.in_((OnlineState.AWAITING_PAYMENT, OnlineState.RECEIVED, OnlineState.ACCEPTED)))
        .group_by(Order.scheduled_for)).all()
    return {t for t, n in rows if n >= store.sf.max_orders_per_slot}


# ======================= cart pricing =======================
def _item_in(i: CartItemIn) -> ItemIn:
    return ItemIn(product_id=i.product_id, variant_id=i.variant_id, quantity=i.quantity, notes=i.notes,
                  modifiers=[ItemModifierIn(modifier_id=m.modifier_id) for m in i.modifiers])


@dataclass
class Cart:
    order: Order
    promo: object | None
    promo_error: str | None
    delivery_error: str | None
    reward_error: str | None = None
    loyalty: dict | None = None


def _build(ctx: Ctx, store: Store, body: QuoteIn, *, email: str | None, customer_id: uuid.UUID | None,
           lock_promo: bool = False) -> Cart:
    """Price a cart exactly as an order would be priced (same code as the POS), without saving it."""
    sf, loc = store.sf, store.location
    delivery = body.fulfillment == "delivery"
    order = Order(location_id=loc.id, channel=OrderChannel.DELIVERY if delivery else OrderChannel.ONLINE,
                  status=OrderStatus.OPEN, paid_cents=0, tip_cents=0, refunded_cents=0,
                  delivery_fee_cents=sf.delivery_fee_cents if delivery else 0)
    sel = selling(store.db, loc.id, ahead=True, stop_id=body.stop_id)  # a truck: that stop's menu and prices
    for i in body.items:
        order.items.append(orders.build_item(ctx, loc.id, _item_in(i), sel.offered, sel.prices))
    orders.recalculate(ctx, order)
    promo = promo_error = delivery_error = None
    if body.promo_code:
        try:
            promo = promos.find(store.db, body.promo_code, location_id=loc.id, channel=body.fulfillment,
                                subtotal_cents=order.subtotal_cents, email=email, customer_id=customer_id,
                                lock=lock_promo)
            promos.apply(order, promo)
            orders.recalculate(ctx, order)
        except promos.PromoInvalid as e:
            promo_error = e.message
    reward_error, loyalty = None, _loyalty_card(store.db, customer_id)
    if body.use_reward:
        if customer_id is None:
            reward_error = "Sign in to use your rewards"
        elif promo is not None:
            reward_error = "Use either a promo code or a reward"
        else:
            from app.core.errors import AppError as _E
            from app.modules.customers import service as crm

            order.customer_id = customer_id
            try:
                crm.apply_reward(store.db, crm.check_redeemable(store.db, order, channel="online"), order)
                orders.recalculate(ctx, order)
            except _E as e:
                reward_error = e.message
    if delivery:
        if not sf.delivery_enabled:
            delivery_error = "This restaurant does not deliver"
        elif order.subtotal_cents < sf.delivery_min_subtotal_cents:
            delivery_error = f"Delivery needs an order of at least ${sf.delivery_min_subtotal_cents / 100:.2f}"
        elif body.postal_code and sf.delivery_postal_prefixes and \
                body.postal_code.upper().replace(" ", "")[:3] not in sf.delivery_postal_prefixes:
            delivery_error = "Sorry, we don't deliver to that postal code"
    elif not sf.pickup_enabled:
        delivery_error = "This restaurant is not taking pickup orders"
    return Cart(order, promo, promo_error, delivery_error, reward_error, loyalty)


def _loyalty_card(db: Session, customer_id: uuid.UUID | None) -> dict | None:
    if customer_id is None:
        return None
    from app.models import LoyaltyAccount
    from app.modules.customers import service as crm

    prog = crm.program(db)
    if prog is None or not prog.enabled or "online" not in (prog.channels or []):
        return None
    acc = db.get(LoyaltyAccount, customer_id)
    return {"name": prog.name, "stamps": acc.stamps if acc else 0, "stamps_required": prog.stamps_required,
            "rewards_available": acc.rewards_available if acc else 0, "reward_label": prog.reward_label}


def _quote_out(cart: Cart, tip_cents: int) -> QuoteOut:
    o = cart.order
    return QuoteOut(
        lines=[QuoteLineOut(product_id=i.product_id, name=i.name, variant_name=i.variant_name, quantity=i.quantity,
                            modifiers=[m.name for m in i.modifiers],
                            unit_price_cents=i.unit_price_cents + i.modifiers_cents,
                            line_total_cents=i.line_total_cents) for i in o.items],
        subtotal_cents=o.subtotal_cents, discount_cents=o.discount_cents, discount_label=o.discount_reason,
        delivery_fee_cents=o.delivery_fee_cents, tax_cents=o.tax_cents,
        taxes=[{"name": t.name, "amount_cents": t.amount_cents} for t in o.taxes], tip_cents=tip_cents,
        total_cents=o.total_cents, charge_cents=o.total_cents + tip_cents, promo_error=cart.promo_error,
        delivery_error=cart.delivery_error, reward_error=cart.reward_error, reward_applied=bool(o.loyalty_reward),
        loyalty=cart.loyalty)


@router.post("/stores/{slug}/quote", response_model=QuoteOut)
def quote(body: QuoteIn, request: Request, store: Store = Depends(store_dep),
          authorization: str | None = Header(default=None)):
    customer = _optional_customer(store, authorization)
    cart = _build(_ctx(store, request), store, body, email=customer.email if customer else None,
                  customer_id=customer.id if customer else None)
    out = _quote_out(cart, body.tip_cents)
    store.db.rollback()  # nothing from a quote is kept
    return out


# ======================= checkout =======================
def _start_payment(db: Session, order: Order, tip_cents: int, key: str, email: str | None) -> PaymentStartOut:
    cfg = payments.online_payment_config(db, order.location_id)
    if cfg is None:
        raise AppError("Online payments are not available right now; choose to pay in store",
                       code="online_payments_unavailable")
    amount = order.balance_due_cents - payments.in_flight_cents(db, order.id)
    pending = db.scalar(select(Payment).where(Payment.order_id == order.id, Payment.method == PaymentMethod.CARD_ONLINE,
                                              Payment.state.in_(payments.IN_FLIGHT)))
    if pending is not None:  # resume the payment already started
        payment, secret = payments.create_online_payment(db, order, amount_cents=0, tip_cents=0,
                                                         key=pending.idempotency_key, receipt_email=email)
    else:
        payment, secret = payments.create_online_payment(db, order, amount_cents=amount, tip_cents=tip_cents,
                                                         key=key, receipt_email=email)
    if not secret:
        raise AppError("The payment could not be started; try again", code="payment_not_started")
    return PaymentStartOut(client_secret=secret, publishable_key=cfg["publishable_key"], account=cfg["account"],
                           amount_cents=payment.charged_cents)


@router.post("/stores/{slug}/checkout", response_model=CheckoutOut, status_code=201)
def checkout(body: CheckoutIn, request: Request, response: Response, store: Store = Depends(store_dep),
             authorization: str | None = Header(default=None)):
    db, sf, loc = store.db, store.sf, store.location
    checkout_limiter.hit(client_ip(request) or "?")
    customer = _optional_customer(store, authorization)

    existing = db.scalar(select(Order).where(Order.client_order_id == f"web:{body.client_order_id}"))
    if existing is not None:  # a retried submit: same order, same payment
        response.status_code = 200
        return _checkout_out(db, existing, body.tip_cents)

    if not accepting(sf) or store.read_only:
        raise Conflict("This restaurant is not taking online orders right now", code="store_paused")
    slots = _slots(store, body.fulfillment, body.stop_id)
    when = body.scheduled_for
    if when is not None:
        when = when.astimezone(UTC).replace(second=0, microsecond=0)
        if not hrs.is_offered(slots, when):
            raise AppError("That time is not available; choose another", code="time_unavailable")
        if sf.max_orders_per_slot and when in _full_slots(store):
            raise AppError("That time is fully booked; choose another", code="time_full")
    elif slots.asap is None:
        raise AppError("We're closed right now; choose a later time", code="closed_now")

    if body.payment == "online":
        if not sf.pay_online or payments.online_payment_config(db, loc.id) is None:
            raise AppError("Online payments are not available right now", code="online_payments_unavailable")
        if body.tip_cents and not (sf.tips_online and payments.location_settings(db, loc.id).tips_enabled):
            raise AppError("Tips are turned off", code="tips_disabled")
    elif not sf.pay_in_store:
        raise AppError("This restaurant takes payment online only", code="pay_online_required")
    if body.fulfillment == "delivery" and body.payment == "in_store" and \
            sf.delivery_provider != DeliveryProviderCode.OWN:
        raise AppError("Delivery orders are paid online", code="pay_online_required")
    if body.fulfillment == "delivery" and not body.contact.phone:
        raise AppError("A phone number is needed for delivery", code="phone_required")

    email = str(body.contact.email).lower()
    lead = lifecycle.lead_minutes(sf, body.fulfillment)
    promised = when or utcnow() + timedelta(minutes=lead)
    pickup_stop = stops.covering(db, loc.id, promised) if stops.enabled(loc) else None
    if body.stop_id is not None and (pickup_stop is None or pickup_stop.id != body.stop_id):
        raise AppError("That pickup time isn't during the stop you chose; choose another time",
                       code="time_unavailable")
    # priced with the menu and prices of the stop the order is collected at
    q = QuoteIn(**body.model_dump(include={"items", "fulfillment", "promo_code", "use_reward", "tip_cents"}),
                postal_code=body.address.postal_code if body.address else None,
                stop_id=pickup_stop.id if pickup_stop else None)
    cart = _build(_ctx(store, request), store, q, email=email, customer_id=customer.id if customer else None,
                  lock_promo=True)
    if cart.promo_error:
        raise AppError(cart.promo_error, code="promo_invalid")
    if cart.reward_error:
        raise AppError(cart.reward_error, code="reward_invalid")
    if cart.delivery_error:
        raise AppError(cart.delivery_error, code="delivery_unavailable")
    if body.tip_cents > max(cart.order.subtotal_cents, 0):
        raise AppError("The tip is larger than the order", code="tip_too_large")

    order = cart.order
    order.order_number = orders.next_order_number(_ctx(store, request), loc.id)
    order.client_order_id = f"web:{body.client_order_id}"
    order.fulfillment_type = FulfillmentType(body.fulfillment)
    order.customer_id = customer.id if customer else None
    order.customer_name, order.customer_email = body.contact.name, email
    order.customer_phone, order.sms_updates = body.contact.phone, body.contact.sms_updates
    order.notes = body.notes
    order.scheduled_for = when
    order.promised_at = promised
    stops.stamp(db, order, order.promised_at)  # a truck: the stop the order is collected at
    order.payment_choice = body.payment
    order.delivery_address = body.address.model_dump() if body.address else None
    order.online_state = OnlineState.AWAITING_PAYMENT
    order.payment_expires_at = utcnow() + timedelta(minutes=get_settings().online_payment_minutes)
    order.tracking_hash = None
    db.add(order)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        set_tenant(db, loc.tenant_id)
        existing = db.scalar(select(Order).where(Order.client_order_id == f"web:{body.client_order_id}"))
        if existing is None:
            raise
        response.status_code = 200
        return _checkout_out(db, existing, body.tip_cents)
    order.tracking_hash = tracking_hash(tracking_token(order.id))
    if cart.promo is not None:
        promos.redeem(db, cart.promo, order)
    if order.loyalty_reward:
        from app.modules.customers import service as crm

        crm.consume(db, order)
    if customer is not None and body.address and not customer.default_address:
        customer.default_address = body.address.model_dump()
    from app.core.audit import record

    record(db, "online_order.placed", location_id=loc.id, entity_type="order", entity_id=order.id,
           ip=client_ip(request),
           data={"order_number": order.order_number, "fulfillment": body.fulfillment, "payment": body.payment,
                 "total_cents": order.total_cents, "scheduled": when.isoformat() if when else None})
    if body.payment == "in_store" or order.total_cents + body.tip_cents == 0:
        lifecycle.submit(db, order)
    db.commit()
    return _checkout_out(db, order, body.tip_cents, start_payment=body.payment == "online")


def _checkout_out(db: Session, order: Order, tip_cents: int, *, start_payment: bool = True) -> CheckoutOut:
    pay, error = None, None
    if start_payment and order.online_state == OnlineState.AWAITING_PAYMENT:
        try:
            pay = _start_payment(db, order, tip_cents, f"online:{order.id}", order.customer_email)
        except AppError as e:
            error = e.message
    db.commit()
    return CheckoutOut(tracking_token=tracking_token(order.id), order=track_out(db, order), payment=pay,
                       payment_error=error)


# ======================= tracking =======================
def _tracked(db: Session, token: str, *, lock: bool = False) -> Order:
    h = tracking_hash(token[:64])
    tid = db.execute(text("SELECT order_track_resolve(:h)"), {"h": h}).scalar()
    if tid is None:
        raise NotFound("Order not found", code="order_not_found")
    set_tenant(db, tid)
    q = select(Order).where(Order.tracking_hash == h)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    order = db.scalar(q)
    if order is None:
        raise NotFound("Order not found", code="order_not_found")
    return order


@router.get("/track/{token}", response_model=TrackOut)
def track(token: str, db: Session = Depends(get_db)):
    order = _tracked(db, token)
    if order.online_state == OnlineState.AWAITING_PAYMENT:
        # Without webhooks (or before one arrives), ask the provider: the customer is waiting on this page.
        provider = get_provider()
        p = db.scalar(select(Payment).where(Payment.order_id == order.id, Payment.state.in_(payments.IN_FLIGHT),
                                            Payment.method == PaymentMethod.CARD_ONLINE))
        if provider is not None and p is not None and p.provider_ref and \
                (p.synced_at is None or utcnow() - p.synced_at > timedelta(seconds=3)):
            payments.sync_payment(payments.Actor(db, source="customer"), p, provider)
            db.commit()
            db.refresh(order)
    return track_out(db, order)


@router.post("/track/{token}/pay", response_model=PaymentStartOut)
def track_pay(token: str, db: Session = Depends(get_db)):
    order = _tracked(db, token, lock=True)
    if order.online_state != OnlineState.AWAITING_PAYMENT:
        raise Conflict("This order does not need a payment", code="nothing_to_pay")
    tip = 0
    out = _start_payment(db, order, tip, f"online:{order.id}:{uuid.uuid4().hex[:8]}", order.customer_email)
    db.commit()
    return out


@router.post("/track/{token}/cancel", response_model=TrackOut)
def track_cancel(token: str, db: Session = Depends(get_db)):
    order = _tracked(db, token, lock=True)
    if order.online_state not in (OnlineState.AWAITING_PAYMENT, OnlineState.RECEIVED):
        raise Conflict("The restaurant has accepted this order; call them to change it", code="not_cancelable")
    lifecycle.cancel(db, order, reason="Cancelled by the customer", by_customer=True)
    db.commit()
    return track_out(db, order)


# ======================= customer accounts =======================
def _account_out(c: Customer) -> CustomerOut:
    return CustomerOut.model_validate(c)


@router.post("/stores/{slug}/account/register", response_model=CustomerTokenOut, status_code=201)
def account_register(body: CustomerRegisterIn, request: Request, store: Store = Depends(store_dep)):
    register_limiter.hit(client_ip(request) or "?")
    c = accounts.register(store.db, email=str(body.email), password=body.password, first_name=body.first_name,
                          last_name=body.last_name, phone=body.phone, marketing_opt_in=body.marketing_opt_in)
    from app.core.audit import record

    record(store.db, "customer.registered", location_id=store.location.id, entity_type="customer", entity_id=c.id,
           ip=client_ip(request), data={"marketing_opt_in": body.marketing_opt_in})
    store.db.commit()
    tok, exp = accounts.token_for(c)
    return CustomerTokenOut(access_token=tok, expires_at=exp, customer=_account_out(c))


@router.post("/stores/{slug}/account/login", response_model=CustomerTokenOut)
def account_login(body: CustomerLoginIn, request: Request, store: Store = Depends(store_dep)):
    c = accounts.login(store.db, email=str(body.email), password=body.password, ip=client_ip(request))
    store.db.commit()
    tok, exp = accounts.token_for(c)
    return CustomerTokenOut(access_token=tok, expires_at=exp, customer=_account_out(c))


@router.post("/stores/{slug}/account/logout-everywhere", status_code=204)
def account_logout_all(store: Store = Depends(store_dep), authorization: str | None = Header(default=None)):
    c = _customer(store, authorization)
    c.token_version += 1
    store.db.commit()


@router.get("/stores/{slug}/account", response_model=CustomerOut)
def account_get(store: Store = Depends(store_dep), authorization: str | None = Header(default=None)):
    return _account_out(_customer(store, authorization))


@router.patch("/stores/{slug}/account", response_model=CustomerOut)
def account_patch(body: CustomerPatch, store: Store = Depends(store_dep),
                  authorization: str | None = Header(default=None)):
    c = _customer(store, authorization)
    data = body.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(c, k, v)
    store.db.commit()
    return _account_out(c)


@router.get("/stores/{slug}/account/orders", response_model=list[HistoryOrderOut])
def account_orders(store: Store = Depends(store_dep), authorization: str | None = Header(default=None)):
    c = _customer(store, authorization)
    db = store.db
    offered = offered_product_ids(db, store.location.id, ahead=True)
    out = []
    from app.models import Delivery

    rows = db.scalars(select(Order).where(Order.customer_id == c.id, Order.online_state.is_not(None),
                                          Order.created_at >= (c.account_created_at or c.created_at))
                      .order_by(Order.created_at.desc()).limit(50))
    slugs = {s.location_id: s.slug for s in db.scalars(select(Storefront))}
    for o in rows:
        items = [i for i in o.items if i.status != OrderItemStatus.VOIDED]
        d = db.scalar(select(Delivery).where(Delivery.order_id == o.id))
        out.append(HistoryOrderOut(
            order_number=o.order_number, store_slug=slugs.get(o.location_id, ""), created_at=o.created_at,
            fulfillment_type=o.fulfillment_type, stage=stage(o, d), total_cents=o.total_cents,
            item_summary=", ".join(f"{i.quantity}× {i.name}" for i in items)[:200],
            tracking_token=tracking_token(o.id),
            reorder=[CartItemIn(product_id=i.product_id, variant_id=i.variant_id, quantity=i.quantity, notes=i.notes,
                                modifiers=[{"modifier_id": m.modifier_id} for m in i.modifiers if m.modifier_id])
                     for i in items if i.product_id and i.product_id in offered]))
    return out


# ======================= QR-code table ordering =======================
@dataclass
class TableRef:
    store: Store
    table: DiningTable


def _table(token: str, db: Session) -> TableRef:
    row = db.execute(text("SELECT tenant_id, location_id, table_id FROM table_qr_resolve(:t)"),
                     {"t": token[:32]}).first()
    if row is None:
        raise NotFound("This code is not valid; ask your server", code="table_not_found")
    set_tenant(db, row.tenant_id)
    sf = db.get(Storefront, row.location_id)
    if sf is None:
        raise NotFound("This code is not valid; ask your server", code="table_not_found")
    store = _store(db, sf.slug, ordering=False)
    table = db.get(DiningTable, row.table_id)
    if table is None or not table.is_active:
        raise NotFound("This code is not valid; ask your server", code="table_not_found")
    return TableRef(store, table)


def table_dep(token: str, db: Session = Depends(get_db)) -> TableRef:
    return _table(token, db)


def _open_session(db: Session, table: DiningTable, sf: Storefront, *, lock: bool = False) -> TableSession | None:
    """The table's open session, closing it first if it has lapsed."""
    q = select(TableSession).where(TableSession.table_id == table.id, TableSession.status == TableSessionStatus.OPEN)
    if lock:
        q = q.with_for_update()
    s = db.scalar(q)
    if s is None:
        return None
    reason = None
    if utcnow() - s.last_activity_at > timedelta(minutes=sf.qr_session_minutes):
        reason = "expired"
    elif s.order_id:
        o = db.get(Order, s.order_id)
        if o is None or o.status in (OrderStatus.CLOSED, OrderStatus.VOIDED):
            reason = "bill_closed"
    if reason:
        s.status, s.closed_at, s.close_reason = TableSessionStatus.CLOSED, utcnow(), reason
        db.flush()
        return None
    return s


def _qr_ready(ref: TableRef) -> None:
    sf = ref.store.sf
    if not sf.qr_enabled:
        raise Conflict("Ordering from the table is not available here; ask your server", code="qr_disabled")
    if ref.table.out_of_service:
        raise Conflict("This table is not in service; ask your server", code="table_out_of_service")


@router.get("/tables/{token}", response_model=TableOut)
def table_info(ref: TableRef = Depends(table_dep)):
    sf = ref.store.sf
    s = _open_session(ref.store.db, ref.table, sf)
    ref.store.db.commit()
    return TableOut(store=store_out(ref.store), table_label=ref.table.label, qr_enabled=sf.qr_enabled,
                    mode=sf.qr_order_mode, session_open=s is not None, assistance=sf.qr_assistance,
                    pay_online=sf.qr_pay_online and
                    payments.online_payment_config(ref.store.db, sf.location_id) is not None)


@router.get("/tables/{token}/menu")
def table_menu(ref: TableRef = Depends(table_dep)):
    menu = location_menu(ref.store.db, ref.store.location.id)
    for p in menu["products"]:
        p.pop("sku", None)
    return menu


@router.post("/tables/{token}/session", response_model=TableSessionOut)
def table_session(request: Request, ref: TableRef = Depends(table_dep)):
    _qr_ready(ref)
    db, sf = ref.store.db, ref.store.sf
    table_limiter.hit(f"join:{client_ip(request)}")
    s = _open_session(db, ref.table, sf, lock=True)
    if s is None:
        if sf.qr_order_mode == QrOrderMode.STAFF:
            raise Conflict("Your server will start ordering for this table", code="session_not_started")
        s = TableSession(location_id=ref.table.location_id, table_id=ref.table.id, last_activity_at=utcnow())
        db.add(s)
        try:
            db.flush()
        except IntegrityError:  # another guest at the table opened it at the same moment
            db.rollback()
            set_tenant(db, ref.table.tenant_id)
            s = _open_session(db, ref.table, sf)
            if s is None:
                raise
    db.commit()
    tok, exp = create_jwt({"tid": ref.table.tenant_id, "sid": s.id, "tbl": ref.table.id}, SESSION_HOURS * 60, "table")
    return TableSessionOut(session_token=tok, expires_at=exp)


def _session(ref: TableRef, token: str | None, *, lock: bool = False) -> TableSession:
    if not token:
        raise Unauthorized("Scan the table's code to start", code="table_session_invalid")
    try:
        claims = decode_jwt(token, "table")
        sid = uuid.UUID(claims["sid"])
        if uuid.UUID(claims["tbl"]) != ref.table.id:
            raise ValueError
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise Unauthorized("Scan the table's code again", code="table_session_invalid") from None
    s = _open_session(ref.store.db, ref.table, ref.store.sf, lock=lock)
    if s is None or s.id != sid:
        ref.store.db.commit()
        raise Unauthorized("This table's ordering session has ended; scan the code again",
                           code="table_session_expired")
    return s


def _table_order(db: Session, s: TableSession, table: DiningTable, *, lock: bool = False) -> Order | None:
    order = None
    if s.order_id:
        order = db.get(Order, s.order_id)
    if order is None:  # a bill the server opened on the POS for this table
        order = db.scalar(select(Order).where(Order.table_id == table.id,
                                              Order.status.in_((OrderStatus.OPEN, OrderStatus.HELD)))
                          .order_by(Order.opened_at.desc()).limit(1))
        if order is not None:
            s.order_id = order.id
    if order is not None and lock:
        db.flush()
        order = db.scalar(select(Order).where(Order.id == order.id).with_for_update()
                          .execution_options(populate_existing=True))
    return order


def _table_out(order: Order | None) -> TableOrderOut:
    if order is None:
        return TableOrderOut(order_number=None, items=[], subtotal_cents=0, discount_cents=0, tax_cents=0,
                             total_cents=0, paid_cents=0, balance_due_cents=0, pending_count=0,
                             fulfillment_status=None)
    return TableOrderOut(
        order_number=order.order_number, items=items_out(order), subtotal_cents=order.subtotal_cents,
        discount_cents=order.discount_cents, tax_cents=order.tax_cents, total_cents=order.total_cents,
        paid_cents=order.paid_cents, balance_due_cents=order.balance_due_cents,
        pending_count=sum(1 for i in order.items if i.status == OrderItemStatus.PENDING),
        fulfillment_status=order.fulfillment_status)


@router.get("/tables/{token}/order", response_model=TableOrderOut)
def table_order(ref: TableRef = Depends(table_dep), x_table_session: str | None = Header(default=None)):
    s = _session(ref, x_table_session)
    order = _table_order(ref.store.db, s, ref.table)
    ref.store.db.commit()
    return _table_out(order)


@router.post("/tables/{token}/items", response_model=TableOrderOut)
def table_items(body: TableItemsIn, request: Request, ref: TableRef = Depends(table_dep),
                x_table_session: str | None = Header(default=None)):
    _qr_ready(ref)
    db, sf, table = ref.store.db, ref.store.sf, ref.table
    table_limiter.hit(f"items:{client_ip(request)}")
    s = _session(ref, x_table_session, lock=True)
    order = _table_order(db, s, table, lock=True)
    if body.client_round_id in (s.round_ids or []):  # a retried submit
        db.commit()
        return _table_out(order)
    ctx = _ctx(ref.store, request)
    if order is None:
        if ref.store.read_only:
            raise Conflict("Ordering from the table is not available right now; ask your server", code="qr_disabled")
        order = Order(location_id=table.location_id, order_number=orders.next_order_number(ctx, table.location_id),
                      channel=OrderChannel.QR, fulfillment_type=FulfillmentType.TABLE, table_id=table.id,
                      status=OrderStatus.OPEN, customer_name=body.name)
        db.add(order)
        db.flush()
        s.order_id = order.id
    elif order.status not in (OrderStatus.OPEN, OrderStatus.HELD):
        raise Conflict("This table's bill is closed; ask your server", code="order_not_editable")
    built = orders.add_items(ctx, order, [_item_in(i) for i in body.items])
    orders.recalculate(ctx, order)
    s.last_activity_at = utcnow()
    s.round_ids = [*(s.round_ids or [])[-19:], body.client_round_id]
    db.flush()
    if sf.qr_auto_send:
        ts = utcnow()
        for i in built:
            i.status, i.sent_at = OrderItemStatus.SENT, ts
        if order.status == OrderStatus.HELD:
            order.status = OrderStatus.OPEN
        kitchen.fire(db, order, built)
    from app.core.audit import record

    record(db, "qr_order.items_added", location_id=table.location_id, entity_type="order", entity_id=order.id,
           ip=client_ip(request), data={"table": table.label, "items": len(built), "sent": sf.qr_auto_send,
                                        "session_id": str(s.id)})
    live(db, table.location_id, "orders")
    db.commit()
    return _table_out(order)


@router.post("/tables/{token}/assist", status_code=204)
def table_assist(body: AssistIn, request: Request, ref: TableRef = Depends(table_dep),
                 x_table_session: str | None = Header(default=None)):
    _qr_ready(ref)
    db, table = ref.store.db, ref.table
    if not ref.store.sf.qr_assistance:
        raise Conflict("Please wave to your server", code="assistance_disabled")
    table_limiter.hit(f"assist:{client_ip(request)}")
    s = _session(ref, x_table_session)
    already = db.scalar(select(AssistanceRequest).where(AssistanceRequest.table_id == table.id,
                                                        AssistanceRequest.kind == body.kind,
                                                        AssistanceRequest.status == AssistanceStatus.OPEN))
    if already is None:
        db.add(AssistanceRequest(location_id=table.location_id, table_id=table.id, session_id=s.id, kind=body.kind,
                                 note=body.note))
        live(db, table.location_id, "assist")
    s.last_activity_at = utcnow()
    db.commit()


@router.post("/tables/{token}/pay", response_model=PaymentStartOut)
def table_pay(body: TablePayIn, ref: TableRef = Depends(table_dep),
              x_table_session: str | None = Header(default=None)):
    _qr_ready(ref)
    db, sf = ref.store.db, ref.store.sf
    if not sf.qr_pay_online:
        raise Conflict("Pay your server at the table", code="qr_pay_disabled")
    s = _session(ref, x_table_session)
    order = _table_order(db, s, ref.table, lock=True)
    if order is None or order.balance_due_cents <= 0:
        raise Conflict("There is nothing to pay", code="nothing_to_pay")
    if body.tip_cents and not payments.location_settings(db, order.location_id).tips_enabled:
        raise AppError("Tips are turned off", code="tips_disabled")
    if body.tip_cents > order.total_cents:
        raise AppError("The tip is larger than the bill", code="tip_too_large")
    s.last_activity_at = utcnow()
    out = _start_payment(db, order, body.tip_cents, f"table:{body.client_payment_id}",
                         str(body.email) if body.email else None)
    db.commit()
    return out


@router.get("/tables/{token}/payments/{client_payment_id}")
def table_payment_status(client_payment_id: str, ref: TableRef = Depends(table_dep),
                         x_table_session: str | None = Header(default=None)):
    """The table's browser polls this after confirming a payment (also works before a webhook arrives)."""
    db = ref.store.db
    p = db.scalar(select(Payment).where(Payment.idempotency_key == f"table:{client_payment_id[:64]}"))
    if p is None or db.get(Order, p.order_id).table_id != ref.table.id:
        raise NotFound("Payment not found")
    provider = get_provider()
    if provider is not None and p.state in payments.IN_FLIGHT:
        payments.sync_payment(payments.Actor(db, source="customer"), p, provider)
        db.commit()
    return {"state": p.state.value, "failure_message": p.failure_message,
            "paid": p.state == PaymentState.SUCCEEDED}
