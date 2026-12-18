"""Staff side of online ordering: back-office settings (storefront, QR codes, promo codes, courier accounts,
customers, message log) and the POS screens for incoming orders, table assistance and deliveries. Also the
courier services' webhooks."""
import logging
import re
import secrets
import uuid
from datetime import datetime

import segno
from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.core import crypto
from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import SessionLocal, set_tenant
from app.core.deps import Ctx, require, require_pos, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.core.permissions import P
from app.models import (
    AssistanceRequest, Customer, Delivery, DeliveryIntegration, DiningTable, FloorArea, Location, Notification, Order,
    PromoCode, Storefront, TableSession,
)
from app.models.enums import (
    AssistanceStatus, DeliveryProviderCode, DeliveryStatus, OnlineState, OrderStatus, TableSessionStatus,
)
from app.modules.common import apply_patch, get_or_404
from app.modules.kitchen.realtime import notify as live
from app.modules.online import deliveries, lifecycle
from app.modules.online.couriers import PROVIDERS, CourierError, make
from app.modules.online.schemas import (
    RESERVED_SLUGS, AcceptIn, AssistanceOut, CustomerAdminOut, DeliveryIntegrationIn, DeliveryIntegrationOut,
    DeliveryOut, NotificationOut, OwnDeliveryStatusIn, PromoIn, PromoOut, RejectIn, StorefrontIn, StorefrontOut,
    TableQrOut,
)
from app.modules.online.tokens import store_url, table_url
from app.modules.orders.schemas import OrderSummaryOut
from app.modules.payments import service as payments

log = logging.getLogger(__name__)
router = APIRouter(tags=["online ordering"])
MANAGE = require(P.ONLINE_MANAGE)
POS = require_pos(P.POS_ACCESS)


def _location(ctx: Ctx, location_id: uuid.UUID) -> Location:
    ctx.principal.require_location(location_id)
    return get_or_404(ctx.db, Location, location_id, "Location")


# ======================= storefront settings =======================
def _slug_from(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "restaurant"
    return base if base not in RESERVED_SLUGS else f"{base}-order"


def _default_storefront(ctx: Ctx, loc: Location) -> Storefront:
    from app.models import Restaurant

    rest = ctx.db.get(Restaurant, loc.restaurant_id)
    base = _slug_from(f"{rest.name} {loc.name}" if rest.name.lower() != loc.name.lower() else rest.name)
    slug = base
    for _ in range(20):  # slugs are unique across the platform; the lookup function sees every tenant
        taken = ctx.db.execute(text("SELECT 1 FROM storefront_resolve(:s)"), {"s": slug}).first()
        if not taken:
            break
        slug = f"{base}-{secrets.token_hex(2)}"
    sf = Storefront(location_id=loc.id, slug=slug)
    ctx.db.add(sf)
    ctx.db.flush()
    return sf


def _storefront(ctx: Ctx, location_id: uuid.UUID, *, create: bool = True) -> Storefront:
    loc = _location(ctx, location_id)
    sf = ctx.db.get(Storefront, location_id)
    if sf is None:
        if not create:
            raise NotFound("Online ordering is not set up for this location")
        sf = _default_storefront(ctx, loc)
        ctx.db.commit()
    return sf


def _sf_out(ctx: Ctx, sf: Storefront) -> StorefrontOut:
    s = get_settings()
    data = {k: getattr(sf, k) for k in StorefrontIn.model_fields}
    return StorefrontOut(**data, location_id=sf.location_id, public_url=store_url(sf.slug),
                         online_payments_ready=payments.online_payment_config(ctx.db, sf.location_id) is not None,
                         email_configured=s.email_configured, sms_configured=s.sms_configured,
                         updated_at=sf.updated_at)


@router.get("/locations/{location_id}/storefront", response_model=StorefrontOut)
def get_storefront(location_id: uuid.UUID, ctx: Ctx = Depends(MANAGE)):
    return _sf_out(ctx, _storefront(ctx, location_id))


@router.put("/locations/{location_id}/storefront", response_model=StorefrontOut)
def put_storefront(location_id: uuid.UUID, body: StorefrontIn, ctx: Ctx = Depends(MANAGE)):
    sf = _storefront(ctx, location_id)
    data = body.model_dump()
    if data["slug"] != sf.slug:
        taken = ctx.db.execute(text("SELECT 1 FROM storefront_resolve(:s)"), {"s": data["slug"]}).first()
        if taken:
            raise Conflict("That web address is taken", code="slug_taken")
    if data["delivery_enabled"] and data["delivery_provider"] != DeliveryProviderCode.OWN:
        integ = deliveries.integration(ctx.db, location_id, data["delivery_provider"])
        if integ is None or not integ.is_active:
            raise AppError("Connect the courier service account first", code="courier_not_connected")
    changes = apply_patch(sf, data)
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("That web address is taken", code="slug_taken") from None
    audit(ctx, "storefront.updated", entity_type="storefront", entity_id=location_id, location_id=location_id,
          data={k: (v if k != "hours" else "changed") for k, v in changes.items()})
    live(ctx.db, location_id, "config")
    ctx.db.commit()
    return _sf_out(ctx, sf)


@router.post("/locations/{location_id}/storefront/pause", response_model=StorefrontOut)
def pause_storefront(location_id: uuid.UUID, until: datetime | None = None, ctx: Ctx = Depends(POS)):
    """Busy? Stop new online orders until a time (None resumes). Allowed from the POS."""
    if ctx.principal.scope == "pos" and location_id != ctx.principal.location_id:
        raise NotFound("Location not found")
    sf = _storefront(ctx, location_id, create=False)
    sf.paused_until = until if until and until > utcnow() else None
    audit(ctx, "storefront.paused" if sf.paused_until else "storefront.resumed", entity_type="storefront",
          entity_id=location_id, location_id=location_id,
          data={"until": sf.paused_until.isoformat() if sf.paused_until else None})
    live(ctx.db, location_id, "config")
    ctx.db.commit()
    return _sf_out(ctx, sf)


# ======================= QR codes =======================
def _qr_rows(ctx: Ctx, location_id: uuid.UUID) -> list[TableQrOut]:
    tables = ctx.db.scalars(select(DiningTable).where(DiningTable.location_id == location_id,
                                                      DiningTable.is_active.is_(True))
                            .order_by(DiningTable.label)).all()
    areas = {a.id: a.name for a in ctx.db.scalars(select(FloorArea).where(FloorArea.location_id == location_id))}
    open_s = {s.table_id: s for s in ctx.db.scalars(select(TableSession).where(
        TableSession.location_id == location_id, TableSession.status == TableSessionStatus.OPEN))}
    return [TableQrOut(table_id=t.id, label=t.label, area=areas.get(t.area_id), url=table_url(t.qr_token)
                       if t.qr_token else None, session_open=t.id in open_s,
                       session_id=open_s[t.id].id if t.id in open_s else None) for t in tables]


@router.get("/locations/{location_id}/table-qr", response_model=list[TableQrOut])
def list_table_qr(location_id: uuid.UUID, ctx: Ctx = Depends(MANAGE)):
    _location(ctx, location_id)
    missing = ctx.db.scalars(select(DiningTable).where(DiningTable.location_id == location_id,
                                                       DiningTable.qr_token.is_(None))).all()
    for t in missing:
        t.qr_token = secrets.token_urlsafe(18)[:24]
    if missing:
        ctx.db.commit()
    return _qr_rows(ctx, location_id)


@router.post("/tables/{table_id}/qr/rotate", response_model=TableQrOut)
def rotate_table_qr(table_id: uuid.UUID, ctx: Ctx = Depends(MANAGE)):
    """A new code for the table (e.g. a printed code was copied). The old code stops working at once."""
    t = get_or_404(ctx.db, DiningTable, table_id, "Table")
    ctx.principal.require_location(t.location_id)
    t.qr_token = secrets.token_urlsafe(18)[:24]
    audit(ctx, "table.qr_rotated", entity_type="table", entity_id=t.id, location_id=t.location_id,
          data={"label": t.label})
    ctx.db.commit()
    return next(r for r in _qr_rows(ctx, t.location_id) if r.table_id == t.id)


@router.get("/tables/{table_id}/qr.svg")
def table_qr_svg(table_id: uuid.UUID, ctx: Ctx = Depends(MANAGE)):
    t = get_or_404(ctx.db, DiningTable, table_id, "Table")
    ctx.principal.require_location(t.location_id)
    if not t.qr_token:
        t.qr_token = secrets.token_urlsafe(18)[:24]
        ctx.db.commit()
    svg = segno.make(table_url(t.qr_token), error="m").svg_inline(scale=8, border=2)
    return Response(svg, media_type="image/svg+xml")


# ======================= promo codes =======================
def _promo_check(ctx: Ctx, body: PromoIn) -> None:
    for lid in body.location_ids:
        ctx.principal.require_location(lid)
        get_or_404(ctx.db, Location, lid, "Location")


@router.get("/promo-codes", response_model=list[PromoOut])
def list_promos(ctx: Ctx = Depends(MANAGE)):
    return ctx.db.scalars(select(PromoCode).order_by(PromoCode.created_at.desc())).all()


@router.post("/promo-codes", response_model=PromoOut, status_code=201)
def create_promo(body: PromoIn, ctx: Ctx = Depends(MANAGE)):
    _promo_check(ctx, body)
    p = PromoCode(**body.model_dump())
    ctx.db.add(p)
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("That code already exists", code="duplicate") from None
    audit(ctx, "promo.created", entity_type="promo_code", entity_id=p.id,
          data={"code": p.code, "type": p.discount_type.value, "value": str(p.value)})
    ctx.db.commit()
    return p


@router.put("/promo-codes/{promo_id}", response_model=PromoOut)
def update_promo(promo_id: uuid.UUID, body: PromoIn, ctx: Ctx = Depends(MANAGE)):
    p = get_or_404(ctx.db, PromoCode, promo_id, "Promo code")
    _promo_check(ctx, body)
    changes = apply_patch(p, body.model_dump())
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("That code already exists", code="duplicate") from None
    audit(ctx, "promo.updated", entity_type="promo_code", entity_id=p.id, data=changes)
    ctx.db.commit()
    return p


@router.delete("/promo-codes/{promo_id}", status_code=204)
def delete_promo(promo_id: uuid.UUID, ctx: Ctx = Depends(MANAGE)):
    """Codes already used are kept (orders refer to them) and switched off instead."""
    p = get_or_404(ctx.db, PromoCode, promo_id, "Promo code")
    audit(ctx, "promo.deleted", entity_type="promo_code", entity_id=p.id, data={"code": p.code})
    if p.redemption_count or ctx.db.scalar(select(func.count()).select_from(Order).where(Order.promo_code_id == p.id)):
        p.is_active = False
    else:
        ctx.db.delete(p)
    ctx.db.commit()


# ======================= courier accounts =======================
def _webhook_url(integ: DeliveryIntegration) -> str:
    return f"{get_settings().public_api_base}/webhooks/delivery/{integ.id}"


def _integ_out(integ: DeliveryIntegration) -> DeliveryIntegrationOut:
    return DeliveryIntegrationOut(id=integ.id, provider=integ.provider, is_active=integ.is_active,
                                  sandbox=integ.sandbox, credential_hint=integ.credential_hint,
                                  pickup_instructions=integ.pickup_instructions, last_error=integ.last_error,
                                  verified_at=integ.verified_at, webhook_url=_webhook_url(integ))


def _provider(code: str) -> DeliveryProviderCode:
    try:
        c = DeliveryProviderCode(code)
    except ValueError:
        c = None
    if c not in PROVIDERS:
        raise NotFound("Unknown courier service")
    return c


@router.get("/locations/{location_id}/delivery-integrations", response_model=list[DeliveryIntegrationOut])
def list_integrations(location_id: uuid.UUID, ctx: Ctx = Depends(MANAGE)):
    _location(ctx, location_id)
    return [_integ_out(i) for i in ctx.db.scalars(select(DeliveryIntegration)
                                                   .where(DeliveryIntegration.location_id == location_id))]


@router.put("/locations/{location_id}/delivery-integrations/{provider}", response_model=DeliveryIntegrationOut)
def put_integration(location_id: uuid.UUID, provider: str, body: DeliveryIntegrationIn, ctx: Ctx = Depends(MANAGE)):
    _location(ctx, location_id)
    code = _provider(provider)
    integ = deliveries.integration(ctx.db, location_id, code)
    if integ is None and body.credentials is None:
        raise AppError("Enter the account's credentials", code="credentials_incomplete")
    if body.credentials is not None:
        creds = {k: v.strip() for k, v in body.credentials.items() if isinstance(v, str) and v.strip()}
        try:
            make(code, creds, sandbox=body.sandbox)
        except CourierError as e:
            raise AppError(e.message, code=e.code) from e
        enc = crypto.encrypt_json(creds)
        ident = creds.get("client_id") or creds.get("key_id") or ""
        hint = f"{'client' if code == DeliveryProviderCode.UBER_DIRECT else 'key'} …{ident[-4:]}" if ident else None
        if integ is None:
            integ = DeliveryIntegration(location_id=location_id, provider=code, credentials_enc=enc)
            ctx.db.add(integ)
        integ.credentials_enc, integ.credential_hint, integ.verified_at, integ.last_error = enc, hint, None, None
    integ.is_active, integ.sandbox, integ.pickup_instructions = body.is_active, body.sandbox, body.pickup_instructions
    ctx.db.flush()
    audit(ctx, "delivery_integration.saved", entity_type="delivery_integration", entity_id=integ.id,
          location_id=location_id, data={"provider": code.value, "sandbox": integ.sandbox,
                                         "is_active": integ.is_active,
                                         "credentials_changed": body.credentials is not None})
    ctx.db.commit()
    return _integ_out(integ)


@router.post("/locations/{location_id}/delivery-integrations/{provider}/test", response_model=DeliveryIntegrationOut)
def test_integration(location_id: uuid.UUID, provider: str, ctx: Ctx = Depends(MANAGE)):
    _location(ctx, location_id)
    integ = deliveries.integration(ctx.db, location_id, _provider(provider))
    if integ is None:
        raise NotFound("Not connected")
    try:
        deliveries.courier_for(integ).check()
        integ.verified_at, integ.last_error = utcnow(), None
    except (CourierError, AppError) as e:
        integ.last_error = e.message[:300]
    audit(ctx, "delivery_integration.tested", entity_type="delivery_integration", entity_id=integ.id,
          location_id=location_id, data={"ok": integ.last_error is None})
    ctx.db.commit()
    return _integ_out(integ)


@router.delete("/locations/{location_id}/delivery-integrations/{provider}", status_code=204)
def delete_integration(location_id: uuid.UUID, provider: str, ctx: Ctx = Depends(MANAGE)):
    _location(ctx, location_id)
    code = _provider(provider)
    integ = deliveries.integration(ctx.db, location_id, code)
    if integ is None:
        return
    sf = ctx.db.get(Storefront, location_id)
    if sf is not None and sf.delivery_enabled and sf.delivery_provider == code:
        raise Conflict("Delivery uses this courier service; choose another first", code="in_use")
    audit(ctx, "delivery_integration.deleted", entity_type="delivery_integration", entity_id=integ.id,
          location_id=location_id, data={"provider": code.value})
    ctx.db.delete(integ)
    ctx.db.commit()


# ======================= customers and messages =======================
@router.get("/customers", response_model=list[CustomerAdminOut])
def list_customers(q: str | None = Query(default=None, max_length=80), limit: int = Query(default=100, ge=1, le=500),
                   ctx: Ctx = Depends(MANAGE)):
    stats = (select(Order.customer_id, func.count().label("n"), func.max(Order.created_at).label("last"))
             .where(Order.customer_id.is_not(None)).group_by(Order.customer_id).subquery())
    stmt = select(Customer, stats.c.n, stats.c.last).outerjoin(stats, stats.c.customer_id == Customer.id)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Customer.email.ilike(like) | Customer.first_name.ilike(like) |
                          Customer.last_name.ilike(like) | Customer.phone.ilike(like))
    rows = ctx.db.execute(stmt.order_by(Customer.created_at.desc()).limit(limit)).all()
    return [CustomerAdminOut.model_validate(c).model_copy(update={"order_count": n or 0, "last_order_at": last})
            for c, n, last in rows]


@router.get("/locations/{location_id}/notifications", response_model=list[NotificationOut])
def list_notifications(location_id: uuid.UUID, limit: int = Query(default=100, ge=1, le=500),
                       ctx: Ctx = Depends(MANAGE)):
    _location(ctx, location_id)
    return ctx.db.scalars(select(Notification).where(Notification.location_id == location_id)
                          .order_by(Notification.created_at.desc()).limit(limit)).all()


# ======================= POS: incoming online orders =======================
def _pos_location(ctx: Ctx, location_id: uuid.UUID | None) -> uuid.UUID:
    p = ctx.principal
    lid = p.location_id if p.scope == "pos" else location_id
    if lid is None:
        raise AppError("location_id is required", code="validation_error")
    p.require_location(lid)
    return lid


def _pos_order(ctx: Ctx, order_id: uuid.UUID) -> Order:
    order = ctx.db.scalar(select(Order).where(Order.id == order_id).with_for_update()
                          .execution_options(populate_existing=True))
    if order is None or not ctx.principal.can_access_location(order.location_id) or order.online_state is None:
        raise NotFound("Order not found")
    return order


class OnlineOrderOut(OrderSummaryOut):
    delivery: DeliveryOut | None = None
    customer_email: str | None = None
    customer_phone: str | None = None
    payment_choice: str | None = None
    reject_reason: str | None = None
    delivery_address: dict | None = None
    fire_at: datetime | None = None
    item_count: int = 0


def _online_out(db, o: Order, d: Delivery | None) -> OnlineOrderOut:  # noqa: ANN001
    from app.models.enums import OrderItemStatus

    out = OnlineOrderOut.model_validate(o)
    return out.model_copy(update={
        "delivery": DeliveryOut.model_validate(d) if d else None,
        "item_count": sum(i.quantity for i in o.items if i.status != OrderItemStatus.VOIDED)})


@router.get("/online-orders", response_model=list[OnlineOrderOut])
def list_online_orders(view: str = Query(default="active", pattern="^(active|scheduled|done)$"),
                       location_id: uuid.UUID | None = None, ctx: Ctx = Depends(POS)):
    """The POS's online-orders panel: new (needs accepting), in progress, scheduled for later, and done today."""
    lid = _pos_location(ctx, location_id)
    stmt = select(Order).where(Order.location_id == lid, Order.online_state.is_not(None),
                               Order.online_state != OnlineState.AWAITING_PAYMENT)
    if view == "active":
        stmt = stmt.where(Order.status.in_((OrderStatus.OPEN, OrderStatus.HELD)),
                          Order.online_state.in_((OnlineState.RECEIVED, OnlineState.ACCEPTED)),
                          (Order.fire_at.is_(None)) | (Order.online_state == OnlineState.RECEIVED))
    elif view == "scheduled":
        stmt = stmt.where(Order.online_state == OnlineState.ACCEPTED, Order.fire_at.is_not(None))
    else:
        stmt = stmt.where((Order.status.in_((OrderStatus.CLOSED, OrderStatus.VOIDED))) |
                          Order.online_state.in_((OnlineState.REJECTED, OnlineState.CANCELED)),
                          Order.created_at >= func.now() - text("interval '24 hours'"))
    rows = ctx.db.scalars(stmt.order_by(Order.promised_at.asc().nulls_last(), Order.created_at).limit(200)).all()
    ds = {d.order_id: d for d in ctx.db.scalars(select(Delivery).where(Delivery.order_id.in_([o.id for o in rows])))}
    return [_online_out(ctx.db, o, ds.get(o.id)) for o in rows]


@router.post("/online-orders/{order_id}/accept", response_model=OnlineOrderOut)
def accept_online_order(order_id: uuid.UUID, body: AcceptIn | None = None, ctx: Ctx = Depends(POS)):
    order = _pos_order(ctx, order_id)
    sf = get_or_404(ctx.db, Storefront, order.location_id, "Storefront")
    lifecycle.accept(ctx.db, order, sf, prep_minutes=body.prep_minutes if body else None,
                     employee_id=ctx.principal.employee_id, device_id=ctx.principal.device_id)
    ctx.db.commit()
    return _online_out(ctx.db, order, ctx.db.scalar(select(Delivery).where(Delivery.order_id == order.id)))


@router.post("/online-orders/{order_id}/reject", response_model=OnlineOrderOut)
def reject_online_order(order_id: uuid.UUID, body: RejectIn, ctx: Ctx = Depends(POS)):
    order = _pos_order(ctx, order_id)
    lifecycle.reject(ctx.db, order, body.reason, employee_id=ctx.principal.employee_id,
                     device_id=ctx.principal.device_id)
    ctx.db.commit()
    return _online_out(ctx.db, order, ctx.db.scalar(select(Delivery).where(Delivery.order_id == order.id)))


@router.post("/online-orders/{order_id}/fire-now", response_model=OnlineOrderOut)
def fire_online_order(order_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    """Send a scheduled order to the kitchen early."""
    order = _pos_order(ctx, order_id)
    if order.online_state != OnlineState.ACCEPTED or order.fire_at is None:
        raise Conflict("This order is not waiting for its time", code="not_scheduled")
    lifecycle.fire(ctx.db, order)
    audit(ctx, "online_order.fired_early", entity_type="order", entity_id=order.id, location_id=order.location_id,
          data={"order_number": order.order_number})
    live(ctx.db, order.location_id, "orders")
    ctx.db.commit()
    return _online_out(ctx.db, order, ctx.db.scalar(select(Delivery).where(Delivery.order_id == order.id)))


# ---------- deliveries ----------
def _delivery(ctx: Ctx, order_id: uuid.UUID) -> tuple[Order, Delivery]:
    order = _pos_order(ctx, order_id)
    d = ctx.db.scalar(select(Delivery).where(Delivery.order_id == order.id).with_for_update())
    if d is None:
        raise NotFound("This order has no delivery")
    return order, d


def _delivery_action(ctx: Ctx, order_id: uuid.UUID, action: str, fn) -> OnlineOrderOut:  # noqa: ANN001
    order, d = _delivery(ctx, order_id)
    fn(d)
    audit(ctx, f"delivery.{action}", entity_type="order", entity_id=order.id, location_id=order.location_id,
          data={"order_number": order.order_number, "provider": d.provider.value, "status": d.status.value})
    ctx.db.commit()
    return _online_out(ctx.db, order, d)


@router.post("/online-orders/{order_id}/delivery/retry", response_model=OnlineOrderOut)
def delivery_retry(order_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    return _delivery_action(ctx, order_id, "retried", lambda d: deliveries.retry(ctx.db, d))


@router.post("/online-orders/{order_id}/delivery/cancel", response_model=OnlineOrderOut)
def delivery_cancel(order_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    return _delivery_action(ctx, order_id, "canceled", lambda d: deliveries.cancel(ctx.db, d))


@router.post("/online-orders/{order_id}/delivery/own", response_model=OnlineOrderOut)
def delivery_own(order_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    return _delivery_action(ctx, order_id, "switched_to_own", lambda d: deliveries.switch_to_own(ctx.db, d))


@router.post("/online-orders/{order_id}/delivery/sync", response_model=OnlineOrderOut)
def delivery_sync(order_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    return _delivery_action(ctx, order_id, "synced", lambda d: deliveries.sync(ctx.db, d))


@router.post("/online-orders/{order_id}/delivery/status", response_model=OnlineOrderOut)
def delivery_own_status(order_id: uuid.UUID, body: OwnDeliveryStatusIn, ctx: Ctx = Depends(POS)):
    """The restaurant's own driver: out for delivery / delivered."""
    def go(d: Delivery) -> None:
        if d.provider != DeliveryProviderCode.OWN:
            raise Conflict("The courier service reports this delivery's status", code="courier_managed")
        to = DeliveryStatus(body.status)
        if to == DeliveryStatus.DELIVERED and d.status not in (DeliveryStatus.PICKED_UP, DeliveryStatus.PENDING):
            raise Conflict("This delivery is not out", code="invalid_state")
        if to == DeliveryStatus.PICKED_UP and d.status != DeliveryStatus.PENDING:
            raise Conflict("Already out for delivery", code="invalid_state")
        deliveries.set_status(ctx.db, d, to)

    return _delivery_action(ctx, order_id, body.status, go)


# ======================= POS: table assistance and QR sessions =======================
@router.get("/assistance", response_model=list[AssistanceOut])
def list_assistance(location_id: uuid.UUID | None = None, ctx: Ctx = Depends(POS)):
    lid = _pos_location(ctx, location_id)
    rows = ctx.db.execute(select(AssistanceRequest, DiningTable.label)
                          .join(DiningTable, DiningTable.id == AssistanceRequest.table_id)
                          .where(AssistanceRequest.location_id == lid,
                                 AssistanceRequest.status == AssistanceStatus.OPEN)
                          .order_by(AssistanceRequest.created_at)).all()
    return [AssistanceOut(id=a.id, table_id=a.table_id, table_label=label, kind=a.kind, note=a.note, status=a.status,
                          created_at=a.created_at) for a, label in rows]


@router.post("/assistance/{request_id}/done", status_code=204)
def resolve_assistance(request_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    a = get_or_404(ctx.db, AssistanceRequest, request_id, "Request")
    ctx.principal.require_location(a.location_id)
    if a.status == AssistanceStatus.OPEN:
        a.status, a.resolved_at, a.resolved_by_employee_id = AssistanceStatus.DONE, utcnow(), ctx.principal.employee_id
        live(ctx.db, a.location_id, "assist")
        ctx.db.commit()


@router.post("/tables/{table_id}/qr-session", response_model=TableQrOut)
def open_table_session(table_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    """Staff-started QR ordering ('staff' mode): guests can order once a server opens the table."""
    t = get_or_404(ctx.db, DiningTable, table_id, "Table")
    ctx.principal.require_location(t.location_id)
    sf = ctx.db.get(Storefront, t.location_id)
    if sf is None or not sf.qr_enabled:
        raise Conflict("Ordering from the table is off for this location", code="qr_disabled")
    s = ctx.db.scalar(select(TableSession).where(TableSession.table_id == t.id,
                                                 TableSession.status == TableSessionStatus.OPEN))
    if s is None:
        s = TableSession(location_id=t.location_id, table_id=t.id, opened_by_employee_id=ctx.principal.employee_id,
                         last_activity_at=utcnow())
        ctx.db.add(s)
        ctx.db.flush()
        audit(ctx, "table_session.opened", entity_type="table", entity_id=t.id, location_id=t.location_id,
              data={"label": t.label})
    else:
        s.last_activity_at = utcnow()
    if not t.qr_token:
        t.qr_token = secrets.token_urlsafe(18)[:24]
    ctx.db.commit()
    return next(r for r in _qr_rows(ctx, t.location_id) if r.table_id == t.id)


@router.post("/tables/{table_id}/qr-session/close", status_code=204)
def close_table_session(table_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    t = get_or_404(ctx.db, DiningTable, table_id, "Table")
    ctx.principal.require_location(t.location_id)
    s = ctx.db.scalar(select(TableSession).where(TableSession.table_id == t.id,
                                                 TableSession.status == TableSessionStatus.OPEN))
    if s is not None:
        s.status, s.closed_at, s.close_reason = TableSessionStatus.CLOSED, utcnow(), "staff"
        audit(ctx, "table_session.closed", entity_type="table", entity_id=t.id, location_id=t.location_id,
              data={"label": t.label})
        ctx.db.commit()


# ======================= courier webhooks =======================
@router.post("/webhooks/delivery/{integration_id}", status_code=204, include_in_schema=False)
async def delivery_webhook(integration_id: uuid.UUID, request: Request):
    """Status pushes from Uber Direct / DoorDash Drive. The body only tells us which delivery changed: the
    status is then read back from the provider with our credentials, so a forged body cannot move an order."""
    body = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    with SessionLocal() as db:
        tid = db.execute(text("SELECT delivery_integration_tenant(:i)"), {"i": integration_id}).scalar()
        if tid is None:
            raise NotFound("Not found")
        set_tenant(db, tid)
        integ = db.get(DeliveryIntegration, integration_id)
        try:
            refs = deliveries.courier_for(integ).verify_webhook(body, headers)
        except CourierError as e:
            log.warning("delivery webhook rejected: %s", e.code)
            raise AppError("Webhook rejected", code=e.code or "invalid_signature") from e
        except ValueError as e:
            raise AppError("Webhook rejected", code="bad_request") from e
        conds = []
        if refs.get("provider_ref"):
            conds.append(Delivery.provider_ref == refs["provider_ref"])
        if refs.get("external_id"):
            conds.append(Delivery.external_id == refs["external_id"])
        if not conds:
            return Response(status_code=204)
        from sqlalchemy import or_

        d = db.scalar(select(Delivery).where(Delivery.integration_id == integ.id, or_(*conds)).with_for_update())
        if d is not None:
            deliveries.sync(db, d)
            db.commit()
    return Response(status_code=204)
