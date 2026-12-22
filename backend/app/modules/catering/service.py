"""Catering engine: an event's custom menu, quote, acceptance, deposit and balance, cancellation policy, and
production. Every catering event owns one ordinary order (``channel = catering``): its lines, taxes, payments,
refunds and kitchen tickets go through the same services as every other channel.

Life of an event: draft (staff, or a customer's request) -> quoted (link sent) -> accepted (customer agrees to the
quote and the cancellation policy, which is copied onto the event) -> confirmed (deposit paid, or none required,
or a manager confirms) -> the kitchen gets it ``production_lead_minutes`` before it must be ready -> handed over.
Cancelling after acceptance applies the agreed policy; before acceptance nothing is kept."""
import base64
import hashlib
import hmac
import math
import uuid
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import record
from app.core.config import get_settings
from app.core.deps import Ctx, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.core.security import sha256_hex
from app.models import (
    CateringEvent,
    CateringPackage,
    CateringPackageItem,
    CateringSettings,
    Location,
    Notification,
    Order,
    OrderItem,
    Payment,
    Product,
    Restaurant,
    Storefront,
    TaxCategory,
)
from app.models.enums import (
    CateringPricing,
    CateringStatus,
    FulfillmentStatus,
    FulfillmentType,
    NotificationChannel,
    NotificationStatus,
    OrderChannel,
    OrderItemStatus,
    OrderStatus,
    PaymentMethod,
    PaymentState,
)
from app.modules.catering.schemas import (
    CancelPreviewOut,
    CateringTaxOut,
    Dietary,
    EventDetailsIn,
    LineIn,
    LineOut,
    PaymentLineOut,
    PolicyTier,
)
from app.modules.kitchen import service as kitchen
from app.modules.kitchen.realtime import notify as live
from app.modules.menu.catalog import offered_product_ids
from app.modules.orders import pricing
from app.modules.orders import service as orders
from app.modules.orders.schemas import ItemIn

OPEN_STATUSES = (CateringStatus.DRAFT, CateringStatus.QUOTED, CateringStatus.ACCEPTED, CateringStatus.CONFIRMED)
EDITABLE_STATUSES = OPEN_STATUSES
CHARGE_NAME = "Cancellation charge"


# ======================= settings, links =======================
def settings_for(db: Session, location_id: uuid.UUID) -> CateringSettings:
    s = db.get(CateringSettings, location_id)
    if s is None:
        s = CateringSettings(location_id=location_id)
        db.add(s)
        db.flush()
    return s


def token_for(event_id: uuid.UUID) -> str:
    """The customer's private link token, derived from the event id with a server key (never stored)."""
    digest = hmac.new(get_settings().jwt_secret.encode(), b"catering:" + event_id.bytes, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest[:24]).decode().rstrip("=")


def customer_url(event_id: uuid.UUID) -> str:
    return f"{get_settings().public_app_url.rstrip('/')}/catering/{token_for(event_id)}"


def request_url(db: Session, location_id: uuid.UUID) -> str | None:
    sf = db.get(Storefront, location_id)
    return f"{get_settings().public_app_url.rstrip('/')}/order/{sf.slug}/catering" if sf else None


def store_name(db: Session, location_id: uuid.UUID) -> str:
    sf = db.get(Storefront, location_id)
    if sf is not None and sf.display_name:
        return sf.display_name
    loc = db.get(Location, location_id)
    return db.get(Restaurant, loc.restaurant_id).name


def policy_of(event: CateringEvent, s: CateringSettings) -> list[dict]:
    """The policy that applies: the one agreed at acceptance, else the location's current one."""
    return event.policy if event.policy is not None else s.cancellation_policy


# ======================= packages =======================
def apply_package(db: Session, pkg: CateringPackage, body) -> None:  # noqa: ANN001  # body: PackageIn
    if db.get(TaxCategory, body.tax_category_id) is None:
        raise AppError("Tax category not found", code="invalid_tax_category")
    for k in ("name", "description", "pricing", "price_cents", "serves", "min_quantity", "tax_category_id",
              "dietary_tags", "image_url", "is_active", "sort_order"):
        setattr(pkg, k, getattr(body, k))
    if pkg.pricing == CateringPricing.PER_PERSON:
        pkg.serves = None
    items = []
    for n, it in enumerate(body.items):
        name = it.name
        if it.product_id is not None:
            p = db.get(Product, it.product_id)
            if p is None or p.restaurant_id != body.restaurant_id:
                raise AppError("Product not found", code="invalid_product")
            name = name or p.name
        if not name:
            raise AppError("Name each item in the package", code="invalid_item")
        items.append(CateringPackageItem(product_id=it.product_id, name=name, quantity=it.quantity, position=n))
    pkg.items = items


# ======================= lines (the custom menu) =======================
def _components(pkg: CateringPackage, quantity: int) -> list[dict]:
    out = []
    for it in pkg.items:
        n = int((Decimal(it.quantity) * quantity).to_integral_value(rounding=ROUND_CEILING))
        out.append({"product_id": str(it.product_id) if it.product_id else None, "name": it.name, "quantity": n})
    return out


def _food_category(db: Session) -> uuid.UUID:
    cat = db.scalar(select(TaxCategory).where(TaxCategory.code == "food"))
    if cat is None:
        raise AppError("Choose a tax category for custom lines", code="invalid_tax_category")
    return cat.id


def build_line(ctx: Ctx, location_id: uuid.UUID, ln: LineIn, offered: set[uuid.UUID]) -> OrderItem:
    db = ctx.db
    if ln.kind == "product":
        return orders.build_item(ctx, location_id, ItemIn(product_id=ln.product_id, variant_id=ln.variant_id,
                                                           quantity=min(ln.quantity, 999), modifiers=ln.modifiers,
                                                           notes=ln.notes), offered)
    if ln.kind == "package":
        pkg = db.get(CateringPackage, ln.package_id)
        loc = db.get(Location, location_id)
        if pkg is None or not pkg.is_active or pkg.restaurant_id != loc.restaurant_id:
            raise AppError("Catering package not available", code="package_unavailable",
                           details={"package_id": str(ln.package_id)})
        if ln.quantity < pkg.min_quantity:
            unit = "people" if pkg.pricing == CateringPricing.PER_PERSON else "packages"
            raise AppError(f"{pkg.name}: at least {pkg.min_quantity} {unit}", code="below_minimum")
        return OrderItem(
            product_id=None, catering_package_id=pkg.id, tax_category_id=pkg.tax_category_id, name=pkg.name,
            variant_name="per person" if pkg.pricing == CateringPricing.PER_PERSON else f"serves {pkg.serves}",
            unit_price_cents=pkg.price_cents, modifiers_cents=0, quantity=ln.quantity,
            line_total_cents=pricing.line_total(pkg.price_cents, 0, ln.quantity), notes=ln.notes,
            components=_components(pkg, ln.quantity), status=OrderItemStatus.PENDING,
            added_by_employee_id=ctx.principal.employee_id)
    cat_id = ln.tax_category_id or _food_category(db)
    if db.get(TaxCategory, cat_id) is None:
        raise AppError("Tax category not found", code="invalid_tax_category")
    return OrderItem(
        product_id=None, tax_category_id=cat_id, name=ln.name, unit_price_cents=ln.unit_price_cents,
        modifiers_cents=0, quantity=ln.quantity,
        line_total_cents=pricing.line_total(ln.unit_price_cents, 0, ln.quantity),
        notes=ln.notes, status=OrderItemStatus.PENDING, added_by_employee_id=ctx.principal.employee_id)


def line_kind(i: OrderItem) -> str:
    return "package" if i.catering_package_id or i.components else "product" if i.product_id else "custom"


def lines_out(order: Order) -> list[LineOut]:
    return [LineOut(id=i.id, kind=line_kind(i), package_id=i.catering_package_id, product_id=i.product_id,
                    variant_id=i.variant_id, modifier_ids=[m.modifier_id for m in i.modifiers if m.modifier_id],
                    tax_category_id=i.tax_category_id, name=i.name,
                    variant_name=i.variant_name, modifiers=[m.name for m in i.modifiers],
                    unit_price_cents=i.unit_price_cents, modifiers_cents=i.modifiers_cents, quantity=i.quantity,
                    line_total_cents=i.line_total_cents, notes=i.notes, components=i.components or [],
                    status=i.status.value)
            for i in order.items if i.status != OrderItemStatus.VOIDED]


def set_lines(ctx: Ctx, event: CateringEvent, order: Order, lines: list[LineIn], *, discount=None,
              delivery_fee_cents: int | None = None) -> None:  # noqa: ANN001
    """Replace the event's menu. Only before anything went to the kitchen."""
    if event.status not in EDITABLE_STATUSES:
        raise Conflict(f"This catering order is {event.status.value}", code="catering_not_editable")
    if any(i.status == OrderItemStatus.SENT for i in order.items):
        raise Conflict("The kitchen already has this order", code="already_in_kitchen")
    offered = offered_product_ids(ctx.db, order.location_id, events=False)  # not today's truck stop menu
    built = [build_line(ctx, order.location_id, ln, offered) for ln in lines]
    order.items = [i for i in order.items if i.status == OrderItemStatus.VOIDED] + built
    if discount is not None:
        order.discount_type, order.discount_value = discount
    if delivery_fee_cents is not None:
        order.delivery_fee_cents = delivery_fee_cents if order.fulfillment_type == FulfillmentType.DELIVERY else 0
    recalc(ctx.db, event, order)


def recalc(db: Session, event: CateringEvent, order: Order) -> None:
    orders.recalculate(SimpleNamespace(db=db), order)
    if event.status in (CateringStatus.DRAFT, CateringStatus.QUOTED):  # fixed once accepted
        event.deposit_cents = int((Decimal(order.total_cents) * event.deposit_percent / 100)
                                  .quantize(Decimal(1), rounding=ROUND_HALF_UP))


# ======================= details =======================
def ready_at(event: CateringEvent, order: Order, s: CateringSettings) -> datetime:
    travel = s.delivery_minutes if order.fulfillment_type == FulfillmentType.DELIVERY else 0
    return event.serve_at - timedelta(minutes=travel)


def apply_details(db: Session, event: CateringEvent, order: Order, d: EventDetailsIn, s: CateringSettings) -> None:
    if d.fulfillment == "delivery" and not s.delivery_enabled and order.fulfillment_type != FulfillmentType.DELIVERY:
        raise AppError("This location does not deliver catering", code="delivery_unavailable")
    event.event_name, event.event_at, event.serve_at, event.guest_count = (d.event_name, d.event_at, d.serve_at,
                                                                           d.guest_count)
    event.contact_name, event.contact_email, event.contact_phone, event.company = (
        d.contact_name, str(d.contact_email) if d.contact_email else None, d.contact_phone, d.company)
    event.event_instructions = d.event_instructions
    event.dietary_counts, event.dietary_notes = d.dietary.counts, d.dietary.notes
    was_delivery = order.fulfillment_type == FulfillmentType.DELIVERY
    order.fulfillment_type = FulfillmentType.DELIVERY if d.fulfillment == "delivery" else FulfillmentType.PICKUP
    order.delivery_address = d.address.model_dump() if d.address and d.fulfillment == "delivery" else None
    if order.fulfillment_type == FulfillmentType.DELIVERY and not was_delivery:
        order.delivery_fee_cents = s.delivery_fee_cents
    elif order.fulfillment_type != FulfillmentType.DELIVERY:
        order.delivery_fee_cents = 0
    order.customer_name = (f"{d.contact_name} ({d.company})" if d.company else d.contact_name)[:120]
    order.customer_phone = d.contact_phone
    order.customer_email = event.contact_email
    order.guest_count = d.guest_count
    order.scheduled_for = event.serve_at
    order.promised_at = ready_at(event, order, s)
    event.balance_due_at = event.serve_at - timedelta(days=s.balance_due_days)
    schedule(db, event, order, s)


def schedule(db: Session, event: CateringEvent, order: Order, s: CateringSettings) -> None:
    """When a confirmed event goes to the kitchen: production lead time before it must be ready."""
    pending = any(i.status == OrderItemStatus.PENDING for i in order.items)
    if event.status == CateringStatus.CONFIRMED and pending and order.status == OrderStatus.OPEN:
        order.fire_at = order.promised_at - timedelta(minutes=s.production_lead_minutes)
    else:
        order.fire_at = None


def check_window(event_at: datetime, s: CateringSettings) -> None:
    """Customer requests: enough notice, not too far ahead."""
    now = utcnow()
    if event_at < now + timedelta(hours=s.min_notice_hours):
        raise AppError(f"Catering needs at least {s.min_notice_hours} hours' notice", code="too_soon")
    if event_at > now + timedelta(days=s.max_days_ahead):
        raise AppError(f"Catering can be booked up to {s.max_days_ahead} days ahead", code="too_far")


def create(ctx: Ctx, location_id: uuid.UUID, d: EventDetailsIn, *, source: str, lines: list[LineIn],
           internal_notes: str | None = None, client_order_id: str | None = None,
           customer_id: uuid.UUID | None = None) -> tuple[CateringEvent, Order]:
    db = ctx.db
    from app.modules.platform import billing

    billing.ensure_can_take_orders(db, ctx.principal.tenant_id)  # read-only accounts take no new orders (8b)
    s = settings_for(db, location_id)
    p = ctx.principal
    order = Order(location_id=location_id, order_number=orders.next_order_number(ctx, location_id),
                  client_order_id=client_order_id, channel=OrderChannel.CATERING, status=OrderStatus.OPEN,
                  server_employee_id=p.employee_id, created_by_employee_id=p.employee_id, device_id=p.device_id,
                  customer_id=customer_id)
    db.add(order)
    db.flush()
    event = CateringEvent(location_id=location_id, order_id=order.id, status=CateringStatus.DRAFT, source=source,
                          deposit_percent=s.deposit_percent, internal_notes=internal_notes, customer_id=customer_id,
                          token_hash="")
    event.id = uuid.uuid4()
    event.token_hash = sha256_hex(token_for(event.id))
    db.add(event)
    apply_details(db, event, order, d, s)
    set_lines(ctx, event, order, lines)
    db.flush()
    _log(db, event, "catering.created", {"source": source, "order_number": order.order_number}, ctx=ctx)
    return event, order


# ======================= quote, acceptance, confirmation =======================
def send_quote(ctx: Ctx, event: CateringEvent, order: Order) -> None:
    if event.status not in (CateringStatus.DRAFT, CateringStatus.QUOTED, CateringStatus.EXPIRED):
        raise Conflict("This quote was already accepted", code="already_accepted")
    if not any(i.status != OrderItemStatus.VOIDED for i in order.items):
        raise AppError("Add the menu before sending the quote", code="empty_quote")
    if not event.contact_email:
        raise AppError("Add the customer's email to send the quote", code="email_required")
    s = settings_for(ctx.db, event.location_id)
    event.status = CateringStatus.QUOTED
    event.quote_version += 1
    event.quote_sent_at = utcnow()
    event.quote_expires_at = min(utcnow() + timedelta(days=s.quote_valid_days), event.event_at)
    recalc(ctx.db, event, order)
    queue_email(ctx.db, event, order, "quote")
    _log(ctx.db, event, "catering.quote_sent", {"version": event.quote_version, "total_cents": order.total_cents},
         ctx=ctx)


def reopen_quote(event: CateringEvent) -> None:
    """The menu or details changed after the quote went out: the customer needs the new version."""
    if event.status in (CateringStatus.QUOTED, CateringStatus.EXPIRED):
        event.status = CateringStatus.DRAFT


def mark_quoted(ctx: Ctx, event: CateringEvent, order: Order) -> None:
    """Staff agreed the menu with the customer directly (no emailed quote)."""
    if not any(i.status != OrderItemStatus.VOIDED for i in order.items):
        raise AppError("Add the menu first", code="empty_quote")
    event.status = CateringStatus.QUOTED
    event.quote_version += 1
    event.quote_expires_at = None
    recalc(ctx.db, event, order)


def staff_name(ctx: Ctx) -> str:
    e = ctx.principal.employee
    return f"{e.first_name} {e.last_name}".strip() if e is not None else "staff"


def accept(db: Session, event: CateringEvent, order: Order, *, by: str, ctx: Ctx | None = None) -> None:
    if event.status != CateringStatus.QUOTED:
        raise Conflict("This quote cannot be accepted now", code="not_acceptable")
    if event.quote_expires_at and event.quote_expires_at < utcnow():
        raise Conflict("This quote has expired; ask the restaurant for a new one", code="quote_expired")
    s = settings_for(db, event.location_id)
    recalc(db, event, order)  # deposit from the final total
    event.status, event.accepted_at, event.accepted_by = CateringStatus.ACCEPTED, utcnow(), by[:120]
    event.policy = [dict(t) for t in s.cancellation_policy]
    _log(db, event, "catering.accepted", {"by": by, "version": event.quote_version,
                                          "deposit_cents": event.deposit_cents}, ctx=ctx)
    if deposit_due(event, order) <= 0:
        confirm(db, event, order, by="no deposit required", ctx=ctx)


def confirm(db: Session, event: CateringEvent, order: Order, *, by: str, ctx: Ctx | None = None) -> None:
    if event.status == CateringStatus.QUOTED:  # e.g. the customer paid the deposit at the counter
        accept(db, event, order, by=by, ctx=ctx)
        if event.status == CateringStatus.CONFIRMED:
            return
    if event.status != CateringStatus.ACCEPTED:
        raise Conflict("Only an accepted quote can be confirmed", code="not_confirmable")
    event.status, event.confirmed_at = CateringStatus.CONFIRMED, utcnow()
    schedule(db, event, order, settings_for(db, event.location_id))
    queue_email(db, event, order, "confirmed")
    _log(db, event, "catering.confirmed", {"by": by, "paid_cents": order.paid_cents}, ctx=ctx)
    live(db, event.location_id, "orders")


def deposit_due(event: CateringEvent, order: Order) -> int:
    return max(event.deposit_cents - (order.paid_cents or 0), 0)


def payment_succeeded(db: Session, order: Order) -> None:
    """Called by the payment service when a payment on a catering order succeeds: the deposit confirms it."""
    event = db.scalar(select(CateringEvent).where(CateringEvent.order_id == order.id).with_for_update())
    if event is None:
        return
    if event.status in (CateringStatus.QUOTED, CateringStatus.ACCEPTED) and deposit_due(event, order) <= 0:
        confirm(db, event, order, by="deposit paid")
    elif event.status == CateringStatus.CANCELLED:
        settle_cancellation(db, event, order)


def decline(db: Session, event: CateringEvent, order: Order, reason: str, *, by: str, ctx: Ctx | None = None) -> None:
    """Turned down before acceptance: nothing is kept, the order is voided."""
    if event.status not in (CateringStatus.DRAFT, CateringStatus.QUOTED, CateringStatus.EXPIRED):
        raise Conflict("An accepted quote is cancelled, not declined", code="not_declinable")
    if order.paid_cents or order.tip_cents:
        raise Conflict("This order has payments; cancel it instead", code="order_has_payments")
    from app.modules.payments import service as payments

    payments.cancel_online_payments(db, order, code="catering_declined")
    event.status, event.cancel_reason, event.cancelled_by, event.cancelled_at = (
        CateringStatus.DECLINED, reason[:300], by, utcnow())
    _void(db, order, f"Catering declined: {reason}")
    if by == "staff":
        queue_email(db, event, order, "declined", extra=reason)
    _log(db, event, "catering.declined", {"by": by, "reason": reason}, ctx=ctx)


# ======================= cancellation =======================
def _tier(policy: list[dict], hours: float) -> dict:
    for t in sorted(policy, key=lambda t: -t["min_hours"]):
        if hours >= t["min_hours"]:
            return t
    return sorted(policy, key=lambda t: t["min_hours"])[0]


def keep_for(event: CateringEvent, order: Order, tier: dict | None) -> int:
    total = order.total_cents
    if tier is None:
        return 0
    k = tier["keep"]
    if k == "none":
        return 0
    if k == "deposit":
        return min(event.deposit_cents, total)
    if k == "all":
        return total
    return int((Decimal(total) * Decimal(tier.get("percent") or 0) / 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _payments(db: Session, order: Order) -> list[Payment]:
    return list(db.scalars(select(Payment).where(Payment.order_id == order.id).order_by(Payment.created_at)))


def online_paid(db: Session, order: Order) -> int:
    from app.modules.payments import service as payments

    return sum(payments.refundable_cents(db, p) for p in _payments(db, order)
               if p.state == PaymentState.SUCCEEDED and p.method == PaymentMethod.CARD_ONLINE)


def cancel_preview(db: Session, event: CateringEvent, order: Order, *, keep_override: int | None = None,
                   at: datetime | None = None) -> CancelPreviewOut:
    hours = ((event.event_at - (at or utcnow())).total_seconds()) / 3600
    tier = _tier(event.policy, hours) if event.policy is not None else None
    keep = keep_for(event, order, tier) if keep_override is None else min(keep_override, order.total_cents)
    paid = order.paid_cents or 0
    refund = max(paid - keep, 0)
    online = min(refund, online_paid(db, order))
    return CancelPreviewOut(hours_notice=round(hours, 1), tier=PolicyTier(**tier) if tier else None,
                            total_cents=order.total_cents, paid_cents=paid, keep_cents=keep, refund_cents=refund,
                            online_refund_cents=online, in_person_refund_cents=refund - online,
                            owed_cents=max(keep - paid, 0))


def cancel(db: Session, event: CateringEvent, order: Order, reason: str, *, by: str,
           keep_override: int | None = None, ctx: Ctx | None = None) -> CancelPreviewOut:
    if event.status in (CateringStatus.DRAFT, CateringStatus.QUOTED, CateringStatus.EXPIRED) and not order.paid_cents:
        decline(db, event, order, reason, by=by, ctx=ctx)
        return cancel_preview(db, event, order)
    if event.status not in OPEN_STATUSES:
        raise Conflict(f"This catering order is {event.status.value}", code="not_cancelable")
    if order.fulfillment_status == FulfillmentStatus.PICKED_UP:
        raise Conflict("This order was already handed over", code="already_handed_over")
    if keep_override is not None:
        keep_override = min(keep_override, keep_for(event, order, {"keep": "all"}))
    preview = cancel_preview(db, event, order, keep_override=keep_override)
    from app.modules.payments import service as payments

    payments.cancel_online_payments(db, order, code="catering_cancelled")
    event.status, event.cancelled_at, event.cancelled_by, event.cancel_reason = (
        CateringStatus.CANCELLED, utcnow(), by, reason[:300])
    event.kept_cents = preview.keep_cents
    order.fire_at = None
    if preview.online_refund_cents:
        payments.refund_order_in_full(db, order, reason=f"Catering cancelled: {reason}",
                                      limit_cents=preview.online_refund_cents, key_prefix="catering-cancel")
        db.flush()  # the refunds already settled the order (refund_settled); keep those changes
    settle_cancellation(db, event, order)
    queue_email(db, event, order, "cancelled", extra=reason)
    _log(db, event, "catering.cancelled", {"by": by, "reason": reason, **preview.model_dump(mode="json",
                                                                                           exclude={"tier"})}, ctx=ctx)
    live(db, event.location_id, "orders")
    return preview


def settle_cancellation(db: Session, event: CateringEvent, order: Order) -> None:
    """Make a cancelled event's order hold only what is kept. Until in-person refunds are made at the POS the charge
    covers what was paid (an order never totals less than its payments); each refund brings it down."""
    from app.modules.payments import service as payments

    ts = utcnow()
    charge = max(event.kept_cents or 0, order.paid_cents or 0)
    first = order.status != OrderStatus.VOIDED and any(
        i.status != OrderItemStatus.VOIDED and i.name != CHARGE_NAME for i in order.items)
    for i in order.items:
        if i.status != OrderItemStatus.VOIDED and i.name != CHARGE_NAME:
            i.status, i.voided_at, i.void_reason = OrderItemStatus.VOIDED, ts, "Catering cancelled"
    if first:
        kitchen.order_voided(db, order)
    line = next((i for i in order.items if i.name == CHARGE_NAME and i.status != OrderItemStatus.VOIDED), None)
    if charge <= 0:
        if line is not None:
            line.status, line.voided_at = OrderItemStatus.VOIDED, ts
        order.discount_type = order.discount_value = None
        order.delivery_fee_cents = 0
        if order.status != OrderStatus.VOIDED:
            order.status, order.voided_at, order.void_reason = OrderStatus.VOIDED, ts, "Catering cancelled"
        orders.recalculate(SimpleNamespace(db=db), order)
        return
    exempt = db.scalar(select(TaxCategory).where(TaxCategory.code == "exempt"))
    if line is None:
        line = OrderItem(product_id=None, tax_category_id=exempt.id if exempt else _food_category(db),
                         name=CHARGE_NAME, unit_price_cents=charge, modifiers_cents=0, quantity=1,
                         line_total_cents=charge, status=OrderItemStatus.SENT, sent_at=ts,
                         notes=event.cancel_reason)
        order.items.append(line)
    line.unit_price_cents = line.line_total_cents = charge
    order.discount_type = order.discount_value = None
    order.delivery_fee_cents = 0
    orders.recalculate(SimpleNamespace(db=db), order)
    payments.maybe_close(payments.Actor(db, source="system"), order)


def refund_settled(db: Session, order: Order) -> None:
    """A refund went through on a catering order: a cancelled event's charge comes down with it."""
    event = db.scalar(select(CateringEvent).where(CateringEvent.order_id == order.id).with_for_update())
    if event is not None and event.status == CateringStatus.CANCELLED:
        settle_cancellation(db, event, order)


def refund_owed(event: CateringEvent, order: Order) -> int:
    if event.status != CateringStatus.CANCELLED:
        return 0
    return max((order.paid_cents or 0) - (event.kept_cents or 0), 0)


# ======================= kitchen =======================
def kitchen_notes(event: CateringEvent) -> str:
    parts = [f"CATERING · {event.guest_count} guests"]
    if event.event_name:
        parts.append(event.event_name)
    if event.dietary_counts:
        parts.append("Dietary: " + ", ".join(f"{n} {k.replace('_', '-')}" for k, n in event.dietary_counts.items()))
    if event.dietary_notes:
        parts.append(event.dietary_notes)
    return " · ".join(parts)[:2000]


def fire(db: Session, event: CateringEvent, order: Order) -> None:
    pending = [i for i in order.items if i.status == OrderItemStatus.PENDING]
    order.fire_at = None
    if not pending:
        return
    ts = utcnow()
    for i in pending:
        i.status, i.sent_at = OrderItemStatus.SENT, ts
    order.notes = kitchen_notes(event)
    kitchen.fire(db, order, pending)
    _log(db, event, "catering.sent_to_kitchen", {"items": len(pending)})


# ======================= stage, money, output =======================
def stage(event: CateringEvent, order: Order) -> str:
    if event.status != CateringStatus.CONFIRMED and event.status != CateringStatus.ACCEPTED:
        return event.status.value
    fs = order.fulfillment_status
    if fs == FulfillmentStatus.PICKED_UP:
        return "completed"
    if fs == FulfillmentStatus.READY:
        return "ready"
    if fs == FulfillmentStatus.IN_KITCHEN:
        return "in_production"
    return event.status.value


def overdue(event: CateringEvent, order: Order) -> bool:
    if event.status not in (CateringStatus.ACCEPTED, CateringStatus.CONFIRMED) or order.balance_due_cents <= 0:
        return False
    return bool(event.balance_due_at and event.balance_due_at < utcnow())


def payments_out(db: Session, order: Order) -> list[PaymentLineOut]:
    return [PaymentLineOut(id=p.id, method=p.method, state=p.state, amount_cents=p.amount_cents, tip_cents=p.tip_cents,
                           refunded_cents=p.refunded_cents, card_brand=p.card_brand, card_last4=p.card_last4,
                           created_at=p.created_at)
            for p in _payments(db, order) if p.state in (PaymentState.SUCCEEDED, PaymentState.PROCESSING)]


def common_out(db: Session, event: CateringEvent, order: Order) -> dict:
    s = settings_for(db, event.location_id)
    return dict(
        order_number=order.order_number, status=event.status, stage=stage(event, order), event_name=event.event_name,
        event_at=event.event_at, serve_at=event.serve_at, guest_count=event.guest_count,
        fulfillment=order.fulfillment_type or FulfillmentType.PICKUP, address=order.delivery_address,
        contact_name=event.contact_name, contact_email=event.contact_email, contact_phone=event.contact_phone,
        company=event.company, event_instructions=event.event_instructions,
        dietary=Dietary(counts=event.dietary_counts or {}, notes=event.dietary_notes), lines=lines_out(order),
        subtotal_cents=order.subtotal_cents, discount_cents=order.discount_cents,
        delivery_fee_cents=order.delivery_fee_cents or 0,
        taxes=[CateringTaxOut(name=t.name, amount_cents=t.amount_cents) for t in order.taxes],
        tax_cents=order.tax_cents,
        total_cents=order.total_cents, paid_cents=order.paid_cents, balance_cents=max(order.balance_due_cents, 0),
        deposit_percent=event.deposit_percent, deposit_cents=event.deposit_cents,
        deposit_due_cents=deposit_due(event, order), balance_due_at=event.balance_due_at,
        quote_version=event.quote_version, quote_expires_at=event.quote_expires_at, accepted_at=event.accepted_at,
        accepted_by=event.accepted_by, policy=[PolicyTier(**t) for t in policy_of(event, s)], terms=s.terms,
        cancelled_at=event.cancelled_at, kept_cents=event.kept_cents, payments=payments_out(db, order))


def event_out(db: Session, event: CateringEvent, order: Order) -> dict:
    loc = db.get(Location, event.location_id)
    return dict(
        common_out(db, event, order), id=event.id, location_id=event.location_id, location_name=loc.name,
        order_id=order.id, source=event.source, ready_at=order.promised_at, fire_at=order.fire_at,
        internal_notes=event.internal_notes, discount_type=order.discount_type, discount_value=order.discount_value,
        tip_cents=order.tip_cents, deposit_paid=event.deposit_cents > 0 and deposit_due(event, order) == 0,
        overdue=overdue(event, order), payment_status=order.payment_status, order_status=order.status,
        fulfillment_status=order.fulfillment_status, quote_sent_at=event.quote_sent_at,
        confirmed_at=event.confirmed_at, cancelled_by=event.cancelled_by, cancel_reason=event.cancel_reason,
        refund_owed_cents=refund_owed(event, order), customer_url=customer_url(event.id), created_at=event.created_at)


def summary_out(event: CateringEvent, order: Order) -> dict:
    return dict(
        id=event.id, location_id=event.location_id, order_id=order.id, order_number=order.order_number,
        status=event.status, stage=stage(event, order), source=event.source, event_name=event.event_name,
        event_at=event.event_at, serve_at=event.serve_at, guest_count=event.guest_count,
        fulfillment=order.fulfillment_type or FulfillmentType.PICKUP, contact_name=event.contact_name,
        company=event.company, total_cents=order.total_cents, paid_cents=order.paid_cents,
        balance_cents=max(order.balance_due_cents, 0), deposit_cents=event.deposit_cents,
        deposit_paid=event.deposit_cents > 0 and deposit_due(event, order) == 0,
        deposit_due_cents=deposit_due(event, order), balance_due_at=event.balance_due_at,
        overdue=overdue(event, order), quote_expires_at=event.quote_expires_at,
        contact_phone=event.contact_phone, created_at=event.created_at)


# ======================= customer messages =======================
def _when(t: datetime, tz: str) -> str:
    return t.astimezone(ZoneInfo(tz)).strftime("%a %b %-d, %Y at %-I:%M %p")


def money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def queue_email(db: Session, event: CateringEvent, order: Order, kind: str, *, extra: str | None = None) -> None:
    """Queue an email to the customer (sent by the background worker; recorded as skipped when email is not set up)."""
    if not event.contact_email:
        return
    loc = db.get(Location, event.location_id)
    name, url, n = store_name(db, event.location_id), customer_url(event.id), f"#{order.order_number}"
    when = _when(event.serve_at, loc.timezone)
    what = event.event_name or "your event"
    texts = {
        "request": (f"{name}: catering request {n} received",
                    f"Thanks, {event.contact_name}. {name} received your catering request for {what} ({when}, "
                    f"{event.guest_count} guests). We will send you a quote shortly.\nYour request: {url}"),
        "quote": (f"{name}: your catering quote {n}",
                  f"Hello {event.contact_name},\n\nYour catering quote for {what} ({when}, {event.guest_count} guests) "
                  f"is ready: {money(order.total_cents)} including taxes"
                  + (f", with a {money(event.deposit_cents)} deposit to confirm" if event.deposit_cents else "")
                  + f".\n\nView, download and accept it here: {url}\n"
                  + (f"This quote is valid until {_when(event.quote_expires_at, loc.timezone)}.\n"
                     if event.quote_expires_at else "")),
        "confirmed": (f"{name}: catering {n} confirmed",
                      f"Your catering for {what} on {when} is confirmed. Balance due: "
                      f"{money(max(order.balance_due_cents, 0))}"
                      + (f" by {_when(event.balance_due_at, loc.timezone)}" if event.balance_due_at else "")
                      + f".\nDetails and invoice: {url}"),
        "reminder": (f"{name}: catering {n} balance due",
                     f"A reminder that the balance of {money(max(order.balance_due_cents, 0))} for {what} "
                     f"({when}) is due by "
                     f"{_when(event.balance_due_at, loc.timezone) if event.balance_due_at else when}."
                     f"\nPay or view the invoice: {url}"),
        "cancelled": (f"{name}: catering {n} cancelled",
                      f"Your catering for {what} ({when}) was cancelled"
                      + (f" ({extra})" if extra else "") + "."
                      + (f" Under the cancellation policy {money(event.kept_cents)} is kept."
                         if event.kept_cents else "")
                      + f"\nDetails: {url}"),
        "declined": (f"{name}: catering request {n}",
                     f"Sorry, {name} cannot take your catering for {what} ({when})"
                     + (f": {extra}" if extra else "") + "."),
    }
    if kind not in texts:
        return
    subject, body = texts[kind]
    configured = get_settings().email_configured
    db.add(Notification(location_id=event.location_id, order_id=order.id, channel=NotificationChannel.EMAIL,
                        kind=f"catering_{kind}", to_address=event.contact_email, subject=subject[:200], body=body,
                        status=NotificationStatus.QUEUED if configured else NotificationStatus.SKIPPED,
                        error=None if configured else "email is not configured on this server"))


def notify_restaurant(db: Session, event: CateringEvent, order: Order) -> None:
    s = settings_for(db, event.location_id)
    if not s.notify_email:
        return
    loc = db.get(Location, event.location_id)
    configured = get_settings().email_configured
    db.add(Notification(
        location_id=event.location_id, order_id=order.id, channel=NotificationChannel.EMAIL,
        kind="catering_new_request", to_address=s.notify_email,
        subject=f"New catering request #{order.order_number}: {event.contact_name}"[:200],
        body=(f"{event.contact_name}{' (' + event.company + ')' if event.company else ''} asked for catering on "
              f"{_when(event.serve_at, loc.timezone)} for {event.guest_count} guests.\n"
              f"Email: {event.contact_email or '-'}  Phone: {event.contact_phone or '-'}\n"
              "Open Back office → Catering to prepare the quote."),
        status=NotificationStatus.QUEUED if configured else NotificationStatus.SKIPPED,
        error=None if configured else "email is not configured on this server"))


# ======================= background work =======================
def release_due(db: Session) -> int:
    """Confirmed catering whose production time has come goes to the kitchen."""
    rows = db.scalars(select(Order).where(Order.channel == OrderChannel.CATERING, Order.status == OrderStatus.OPEN,
                                          Order.fire_at <= utcnow()).with_for_update(skip_locked=True)).all()
    n = 0
    for o in rows:
        event = db.scalar(select(CateringEvent).where(CateringEvent.order_id == o.id))
        if event is not None and event.status == CateringStatus.CONFIRMED:
            fire(db, event, o)
            n += 1
        else:
            o.fire_at = None
    return n


def expire_quotes(db: Session) -> int:
    rows = db.scalars(select(CateringEvent).where(CateringEvent.status == CateringStatus.QUOTED,
                                                  CateringEvent.quote_expires_at <= utcnow())
                      .with_for_update(skip_locked=True)).all()
    for e in rows:
        e.status = CateringStatus.EXPIRED
        _log(db, e, "catering.quote_expired", {"version": e.quote_version})
    return len(rows)


def send_reminders(db: Session) -> int:
    rows = db.execute(select(CateringEvent, Order).join(Order, Order.id == CateringEvent.order_id).where(
        CateringEvent.status.in_((CateringStatus.ACCEPTED, CateringStatus.CONFIRMED)),
        CateringEvent.reminder_sent_at.is_(None),
        CateringEvent.balance_due_at <= utcnow() + timedelta(days=2),
        Order.total_cents > Order.paid_cents)).all()
    for e, o in rows:
        e.reminder_sent_at = utcnow()
        queue_email(db, e, o, "reminder")
    return len(rows)


# ======================= production schedule =======================
def production(db: Session, location_id: uuid.UUID, day: str) -> dict:
    loc = db.get(Location, location_id)
    tz = ZoneInfo(loc.timezone)
    start = datetime.fromisoformat(day).replace(tzinfo=tz)
    end = start + timedelta(days=1)
    rows = db.execute(select(CateringEvent, Order).join(Order, Order.id == CateringEvent.order_id).where(
        CateringEvent.location_id == location_id, CateringEvent.serve_at >= start, CateringEvent.serve_at < end,
        CateringEvent.status.in_((CateringStatus.ACCEPTED, CateringStatus.CONFIRMED)))
        .order_by(CateringEvent.serve_at)).all()
    resolve = kitchen.resolver(db, location_id)
    prep: dict[tuple, dict] = {}

    def add(product_id: uuid.UUID | None, name: str, qty: int, number: int) -> None:
        st = resolve(product_id)
        station = None if st is kitchen._SKIP else st.name  # noqa: SLF001
        key = (str(product_id) if product_id else name.lower(), station)
        row = prep.setdefault(key, {"product_id": product_id, "name": name, "quantity": 0, "station": station,
                                    "events": []})
        row["quantity"] += qty
        if number not in row["events"]:
            row["events"].append(number)

    events = []
    for e, o in rows:
        for i in o.items:
            if i.status == OrderItemStatus.VOIDED:
                continue
            if i.components:
                for c in i.components:
                    add(uuid.UUID(c["product_id"]) if c.get("product_id") else None, c["name"], c["quantity"],
                        o.order_number)
            else:
                add(i.product_id, i.name + (f" · {i.variant_name}" if i.variant_name else ""), i.quantity,
                    o.order_number)
        events.append(dict(id=e.id, order_id=o.id, order_number=o.order_number, stage=stage(e, o),
                           event_name=e.event_name, contact_name=e.contact_name, company=e.company,
                           guest_count=e.guest_count, fulfillment=o.fulfillment_type or FulfillmentType.PICKUP,
                           serve_at=e.serve_at, ready_at=o.promised_at, fire_at=o.fire_at, address=o.delivery_address,
                           dietary=Dietary(counts=e.dietary_counts or {}, notes=e.dietary_notes),
                           event_instructions=e.event_instructions, balance_cents=max(o.balance_due_cents, 0),
                           lines=lines_out(o)))
    lines = sorted(prep.values(), key=lambda r: (r["station"] or "~", r["name"]))
    return {"date": day, "timezone": loc.timezone, "events": events, "prep": lines}


# ======================= helpers =======================
def load(db: Session, event_id: uuid.UUID, *, lock: bool = False) -> tuple[CateringEvent, Order]:
    q = select(CateringEvent).where(CateringEvent.id == event_id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    event = db.scalar(q)
    if event is None:
        raise NotFound("Catering order not found")
    order = db.scalar(select(Order).where(Order.id == event.order_id).with_for_update()
                      .execution_options(populate_existing=True)) if lock else db.get(Order, event.order_id)
    return event, order


def _void(db: Session, order: Order, reason: str) -> None:
    from app.modules.online.lifecycle import void_order

    void_order(db, order, reason[:200])


def _log(db: Session, event: CateringEvent, action: str, data: dict, *, ctx: Ctx | None = None) -> None:
    if ctx is not None and ctx.principal.scope != "customer":
        from app.core.audit import audit

        audit(ctx, action, entity_type="catering_event", entity_id=event.id, location_id=event.location_id, data=data)
    else:
        record(db, action, location_id=event.location_id, entity_type="catering_event", entity_id=event.id,
               data=data, ip=ctx.ip if ctx else None)


def guests_hint(pkg: CateringPackage, guests: int) -> int:
    """Suggested quantity of a package for a guest count."""
    if pkg.pricing == CateringPricing.PER_PERSON:
        return max(guests, pkg.min_quantity)
    return max(math.ceil(guests / (pkg.serves or 1)), pkg.min_quantity)


# ======================= documents =======================
def store_info(db: Session, location_id: uuid.UUID) -> dict:
    loc = db.get(Location, location_id)
    rest = db.get(Restaurant, loc.restaurant_id)
    sf = db.get(Storefront, location_id)
    return {"name": store_name(db, location_id), "timezone": loc.timezone, "phone": loc.phone,
            "address": ", ".join(x for x in (loc.address_line1, loc.address_line2, loc.city, loc.province,
                                             loc.postal_code) if x),
            "tax_number": rest.gst_hst_number, "brand_color": sf.brand_color if sf else None,
            "logo_url": sf.logo_url if sf else None}


def document(db: Session, event: CateringEvent, order: Order, kind: str | None = None) -> tuple[bytes, str]:
    """The quote (before acceptance) or invoice (after) as a PDF, with its file name."""
    from app.modules.catering import pdf

    if kind is None:
        kind = "quote" if event.status in (CateringStatus.DRAFT, CateringStatus.QUOTED, CateringStatus.EXPIRED,
                                           CateringStatus.DECLINED) else "invoice"
    data = common_out(db, event, order)
    return pdf.render(data, kind=kind, store=store_info(db, event.location_id)), \
        f"catering-{order.order_number}-{kind}.pdf"
