import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import SessionLocal, set_tenant
from app.core.deps import Ctx, get_ctx, require, require_pos, utcnow
from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.core.permissions import P
from app.models import (
    Device, Employee, Location, MerchantAccount, Order, Payment, Refund, Restaurant, TerminalReader, Tenant,
    WebhookEvent,
)
from app.models.enums import MerchantStatus, PaymentMethod, PaymentState, ReaderStatus, RefundState
from app.modules.common import apply_patch, get_or_404
from app.modules.orders import service as orders
from app.modules.orders.schemas import OrderOut
from app.modules.payments import service as svc
from app.modules.payments.gateway import get_provider, require_provider
from app.modules.payments.provider import Address, ProviderError
from app.modules.payments.schemas import (
    DefaultReaderIn, LinkOut, MerchantAccountOut, PaymentCreate, PaymentOut, PaymentSettingsIn, PaymentSettingsOut,
    PaymentsStatusOut, ReaderCreate, ReaderOut, ReaderPatch, RefundCreate, RefundOut, SimulateIn, SplitIn, SplitOut,
    TransactionOut, TransactionPage,
)

log = logging.getLogger(__name__)
router = APIRouter(tags=["payments"])
TAKE = require_pos(P.POS_ACCESS, P.PAYMENTS_TAKE)


def _provider_call(fn):
    try:
        return fn()
    except ProviderError as e:
        raise AppError(e.message, code=e.code or "provider_error") from e


def _result(ctx: Ctx, payment: Payment) -> dict:
    order = ctx.db.get(Order, payment.order_id)
    ctx.db.refresh(order)
    return {"payment": PaymentOut.model_validate(payment), "order": OrderOut.model_validate(order)}


def _payment(ctx: Ctx, payment_id: uuid.UUID) -> Payment:
    p = ctx.db.get(Payment, payment_id)
    if p is None or not ctx.principal.can_access_location(p.location_id):
        raise NotFound("Payment not found")
    if not ctx.principal.has(P.PAYMENTS_VIEW) and p.employee_id != ctx.principal.employee_id:
        orders.load(ctx, p.order_id)  # staff see payments on orders they can see
    return p


# ======================= merchant account (Stripe Connect) =======================
def _merchant(ctx: Ctx, restaurant_id: uuid.UUID) -> MerchantAccount | None:
    get_or_404(ctx.db, Restaurant, restaurant_id, "Restaurant")
    return ctx.db.scalar(select(MerchantAccount).where(MerchantAccount.restaurant_id == restaurant_id))


@router.get("/restaurants/{restaurant_id}/payments-status", response_model=PaymentsStatusOut)
def payments_status(restaurant_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    provider = get_provider()
    m = _merchant(ctx, restaurant_id)
    return PaymentsStatusOut(card_provider_configured=provider is not None,
                             test_mode=bool(provider and provider.test_mode),
                             merchant_account=MerchantAccountOut.model_validate(m) if m else None)


@router.post("/restaurants/{restaurant_id}/merchant-account", response_model=MerchantAccountOut, status_code=201)
def create_merchant_account(restaurant_id: uuid.UUID, ctx: Ctx = Depends(require(P.TENANT_MANAGE))):
    """Create the restaurant's own Stripe account (connected account, direct charges)."""
    provider = require_provider()
    if _merchant(ctx, restaurant_id) is not None:
        raise Conflict("This restaurant already has a payment account", code="merchant_exists")
    rest = ctx.db.get(Restaurant, restaurant_id)
    tenant = ctx.db.get(Tenant, ctx.tenant_id)
    info = _provider_call(lambda: provider.create_account(
        country=tenant.country, email=rest.email or (ctx.principal.employee.email if ctx.principal.employee else None),
        business_name=rest.name, idempotency_key=f"acct-{restaurant_id}",
        metadata={"tenant_id": str(ctx.tenant_id), "restaurant_id": str(restaurant_id)}))
    s = get_settings()
    m = MerchantAccount(restaurant_id=restaurant_id, provider=provider.code, provider_account_id=info.provider_ref,
                        platform_fee_bps=s.platform_fee_bps, platform_fee_fixed_cents=s.platform_fee_fixed_cents)
    svc.apply_account_info(m, info)
    ctx.db.add(m)
    ctx.db.flush()
    audit(ctx, "merchant_account.created", entity_type="merchant_account", entity_id=m.id,
          data={"restaurant_id": str(restaurant_id), "account": info.provider_ref})
    ctx.db.commit()
    return m


@router.post("/restaurants/{restaurant_id}/merchant-account/onboarding-link", response_model=LinkOut)
def onboarding_link(restaurant_id: uuid.UUID, ctx: Ctx = Depends(require(P.TENANT_MANAGE))):
    """A short-lived Stripe-hosted onboarding link: identity and bank details go to Stripe, not us."""
    provider = require_provider()
    m = _merchant(ctx, restaurant_id)
    if m is None:
        raise NotFound("Create the payment account first")
    base = get_settings().public_app_url.rstrip("/")
    url = _provider_call(lambda: provider.onboarding_link(
        m.provider_account_id, refresh_url=f"{base}/admin/payments?onboarding=refresh",
        return_url=f"{base}/admin/payments?onboarding=return"))
    return LinkOut(url=url)


@router.post("/restaurants/{restaurant_id}/merchant-account/sync", response_model=MerchantAccountOut)
def sync_merchant_account(restaurant_id: uuid.UUID, ctx: Ctx = Depends(require(P.TENANT_MANAGE))):
    provider = require_provider()
    m = _merchant(ctx, restaurant_id)
    if m is None:
        raise NotFound("No payment account")
    changes = svc.apply_account_info(m, _provider_call(lambda: provider.retrieve_account(m.provider_account_id)))
    if changes:
        audit(ctx, "merchant_account.updated", entity_type="merchant_account", entity_id=m.id, data=changes)
    ctx.db.commit()
    return m


# ======================= location payment settings =======================
@router.get("/locations/{location_id}/payment-settings", response_model=PaymentSettingsOut)
def get_payment_settings(location_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    ctx.principal.require_location(location_id)
    get_or_404(ctx.db, Location, location_id, "Location")
    s = svc.location_settings(ctx.db, location_id)
    ctx.db.commit()
    return s


@router.patch("/locations/{location_id}/payment-settings", response_model=PaymentSettingsOut)
def patch_payment_settings(location_id: uuid.UUID, body: PaymentSettingsIn,
                           ctx: Ctx = Depends(require(P.PAYMENTS_MANAGE))):
    ctx.principal.require_location(location_id)
    get_or_404(ctx.db, Location, location_id, "Location")
    s = svc.location_settings(ctx.db, location_id)
    changes = apply_patch(s, body.model_dump(exclude_unset=True))
    if changes:
        audit(ctx, "payment_settings.updated", entity_type="location", entity_id=location_id, data=changes,
              location_id=location_id)
    ctx.db.commit()
    return s


# ======================= card readers =======================
def _reader(ctx: Ctx, reader_id: uuid.UUID) -> TerminalReader:
    r = get_or_404(ctx.db, TerminalReader, reader_id, "Reader")
    ctx.principal.require_location(r.location_id)
    return r


@router.get("/readers", response_model=list[ReaderOut])
def list_readers(location_id: uuid.UUID | None = None, ctx: Ctx = Depends(get_ctx)):
    q = select(TerminalReader).where(TerminalReader.is_active.is_(True)).order_by(TerminalReader.label)
    p = ctx.principal
    if p.scope == "pos":
        q = q.where(TerminalReader.location_id == p.location_id)
    elif location_id:
        p.require_location(location_id)
        q = q.where(TerminalReader.location_id == location_id)
    elif not p.all_locations:
        q = q.where(TerminalReader.location_id.in_(p.location_ids or [uuid.UUID(int=0)]))
    return ctx.db.scalars(q).all()


@router.post("/readers", response_model=ReaderOut, status_code=201)
def register_reader(body: ReaderCreate, ctx: Ctx = Depends(require(P.PAYMENTS_MANAGE))):
    """Register a smart reader with the pairing code it shows on screen. In test mode the code
    ``simulated-wpe`` (or ``simulated-s700``) registers Stripe's simulated reader."""
    provider = require_provider()
    ctx.principal.require_location(body.location_id)
    loc = get_or_404(ctx.db, Location, body.location_id, "Location")
    m = svc.merchant_for_location(ctx.db, loc.id)
    if m is None or not m.charges_enabled:
        raise AppError("Finish setting up the restaurant's payment account first", code="merchant_not_ready")
    if not (loc.address_line1 and loc.city and loc.postal_code):
        raise AppError("Add the location's street address, city and postal code first (card readers need it)",
                       code="location_address_required")
    settings = svc.location_settings(ctx.db, loc.id)
    acct = m.provider_account_id
    tml = _provider_call(lambda: provider.ensure_terminal_location(
        acct, existing=settings.provider_location_id, display_name=loc.name,
        address=Address(line1=loc.address_line1, line2=loc.address_line2, city=loc.city, state=loc.province,
                        postal_code=loc.postal_code), idempotency_key=f"tml-{loc.id}"))
    settings.provider_location_id = tml
    ctx.db.commit()  # keep the Terminal location even if pairing fails
    code = body.registration_code.strip()
    info = _provider_call(lambda: provider.register_reader(
        acct, registration_code=code, label=body.label, location=tml,
        metadata={"tenant_id": str(ctx.tenant_id), "location_id": str(loc.id)}))
    r = TerminalReader(location_id=loc.id, merchant_account_id=m.id, provider=provider.code,
                       provider_reader_id=info.provider_ref, label=body.label,
                       is_simulated=code.startswith("simulated-") and provider.test_mode)
    svc.apply_reader_info(r, info)
    ctx.db.add(r)
    ctx.db.flush()
    audit(ctx, "reader.registered", entity_type="reader", entity_id=r.id, location_id=loc.id,
          data={"label": r.label, "device_type": r.device_type, "reader": r.provider_reader_id})
    ctx.db.commit()
    return r


@router.patch("/readers/{reader_id}", response_model=ReaderOut)
def patch_reader(reader_id: uuid.UUID, body: ReaderPatch, ctx: Ctx = Depends(require(P.PAYMENTS_MANAGE))):
    r = _reader(ctx, reader_id)
    changes = apply_patch(r, body.model_dump(exclude_unset=True))
    if changes:
        audit(ctx, "reader.updated", entity_type="reader", entity_id=r.id, data=changes, location_id=r.location_id)
    ctx.db.commit()
    return r


@router.post("/readers/{reader_id}/sync", response_model=ReaderOut)
def sync_reader(reader_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    provider = require_provider()
    r = _reader(ctx, reader_id)
    acct = ctx.db.get(MerchantAccount, r.merchant_account_id).provider_account_id
    svc.apply_reader_info(r, _provider_call(lambda: provider.retrieve_reader(acct, r.provider_reader_id)))
    ctx.db.commit()
    return r


@router.delete("/readers/{reader_id}", status_code=204)
def delete_reader(reader_id: uuid.UUID, ctx: Ctx = Depends(require(P.PAYMENTS_MANAGE))):
    provider = require_provider()
    r = _reader(ctx, reader_id)
    if ctx.db.scalar(select(Payment.id).where(Payment.reader_id == r.id, Payment.state.in_(svc.IN_FLIGHT))):
        raise Conflict("The reader has a payment in progress", code="reader_busy")
    acct = ctx.db.get(MerchantAccount, r.merchant_account_id).provider_account_id
    _provider_call(lambda: provider.delete_reader(acct, r.provider_reader_id))
    r.is_active, r.status = False, ReaderStatus.OFFLINE
    for d in ctx.db.scalars(select(Device).where(Device.default_reader_id == r.id)):
        d.default_reader_id = None
    audit(ctx, "reader.removed", entity_type="reader", entity_id=r.id, location_id=r.location_id,
          data={"label": r.label})
    ctx.db.commit()
    return Response(status_code=204)


@router.put("/devices/{device_id}/default-reader", status_code=204)
def set_default_reader(device_id: uuid.UUID, body: DefaultReaderIn, ctx: Ctx = Depends(require(P.PAYMENTS_MANAGE))):
    d = get_or_404(ctx.db, Device, device_id, "Device")
    ctx.principal.require_location(d.location_id)
    if body.reader_id:
        r = _reader(ctx, body.reader_id)
        if r.location_id != d.location_id or not r.is_active:
            raise AppError("The reader must be at the terminal's location", code="invalid_reader")
    audit(ctx, "device.default_reader_set", entity_type="device", entity_id=d.id, location_id=d.location_id,
          data={"reader_id": str(body.reader_id) if body.reader_id else None})
    d.default_reader_id = body.reader_id
    ctx.db.commit()
    return Response(status_code=204)


# ======================= terminal: taking payments =======================
@router.get("/pos/payments/config")
def pos_payment_config(ctx: Ctx = Depends(require_pos(P.POS_ACCESS))):
    """What this terminal can accept right now, and why not if it cannot take cards."""
    loc_id = ctx.principal.location_id
    s = svc.location_settings(ctx.db, loc_id)
    provider = get_provider()
    m = svc.merchant_for_location(ctx.db, loc_id)
    readers = ctx.db.scalars(select(TerminalReader).where(TerminalReader.location_id == loc_id,
                                                          TerminalReader.is_active.is_(True))
                             .order_by(TerminalReader.label)).all()
    reason = None
    if not s.card_enabled:
        reason = "Card payments are turned off at this location"
    elif provider is None:
        reason = "Card payments are not configured on this server"
    elif m is None or not m.charges_enabled:
        reason = "The restaurant's payment account is not ready to take cards"
    elif not readers:
        reason = "No card reader is registered at this location"
    device = ctx.db.get(Device, ctx.principal.device_id)
    ctx.db.commit()
    return {
        "cash_enabled": s.cash_enabled, "card_enabled": reason is None, "card_unavailable_reason": reason,
        "tips_enabled": s.tips_enabled, "tip_percentages": s.tip_percentages,
        "tip_custom_allowed": s.tip_custom_allowed, "test_mode": bool(provider and provider.test_mode),
        "readers": [ReaderOut.model_validate(r) for r in readers],
        "default_reader_id": device.default_reader_id if device else None,
        "can_refund": ctx.principal.has(P.PAYMENTS_REFUND),
    }


@router.get("/orders/{order_id}/payments", response_model=list[PaymentOut])
def order_payments(order_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    orders.load(ctx, order_id)
    return ctx.db.scalars(select(Payment).where(Payment.order_id == order_id).order_by(Payment.created_at)).all()


@router.post("/orders/{order_id}/payments", status_code=201)
def take_payment(order_id: uuid.UUID, body: PaymentCreate, ctx: Ctx = Depends(TAKE)):
    """Cash is recorded immediately. Card payments are sent to the reader and stay ``pending``
    until the provider confirms them; follow them with ``POST /payments/{id}/sync``."""
    payment = svc.create_payment(ctx, order_id, body)
    return _result(ctx, payment)


@router.post("/orders/{order_id}/split", response_model=SplitOut)
def split_order(order_id: uuid.UUID, body: SplitIn, ctx: Ctx = Depends(get_ctx)):
    order = orders.load(ctx, order_id)
    return SplitOut(balance_due_cents=order.balance_due_cents,
                    shares=svc.split_quote(ctx.db, order, body.mode, body.ways, body.item_ids))


@router.post("/payments/{payment_id}/sync")
def sync_payment(payment_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    """Ask the provider for the payment's real state (the terminal polls this while waiting)."""
    payment = _payment(ctx, payment_id)
    if payment.method == PaymentMethod.CARD_PRESENT and payment.state in svc.IN_FLIGHT:
        provider = require_provider()
        actor = svc.Actor(ctx.db, source="reconcile", ctx=ctx)
        _provider_call(lambda: svc.sync_payment(actor, payment, provider))
        ctx.db.commit()
    return _result(ctx, payment)


@router.post("/payments/{payment_id}/cancel")
def cancel_payment(payment_id: uuid.UUID, ctx: Ctx = Depends(TAKE)):
    payment = _payment(ctx, payment_id)
    provider = require_provider()
    actor = svc.Actor(ctx.db, source="staff", ctx=ctx)
    try:
        _provider_call(lambda: svc.cancel_card_payment(actor, payment, provider))
    finally:
        ctx.db.commit()  # keep what we learned even if the cancel was refused
    return _result(ctx, payment)


@router.post("/payments/{payment_id}/simulate")
def simulate_card(payment_id: uuid.UUID, body: SimulateIn, ctx: Ctx = Depends(TAKE)):
    """Test mode only: present one of Stripe's test cards to Stripe's simulated reader."""
    provider = require_provider()
    payment = _payment(ctx, payment_id)
    reader = ctx.db.get(TerminalReader, payment.reader_id) if payment.reader_id else None
    if not provider.test_mode or reader is None or not reader.is_simulated:
        raise Forbidden("Only available for simulated readers in test mode", code="not_test_mode")
    if payment.state not in svc.IN_FLIGHT:
        raise Conflict(f"Payment is already {payment.state.value}", code="payment_final")
    acct = ctx.db.get(MerchantAccount, payment.merchant_account_id).provider_account_id
    _provider_call(lambda: provider.simulate_card_tap(acct, reader.provider_reader_id, card=body.card))
    actor = svc.Actor(ctx.db, source="reconcile", ctx=ctx)
    _provider_call(lambda: svc.sync_payment(actor, payment, provider))
    ctx.db.commit()
    return _result(ctx, payment)


# ======================= refunds =======================
@router.post("/payments/{payment_id}/refunds", status_code=201)
def refund_payment(payment_id: uuid.UUID, body: RefundCreate, ctx: Ctx = Depends(get_ctx)):
    payment = _payment(ctx, payment_id)
    approver = orders.authorize(ctx, P.PAYMENTS_REFUND, body.approval, payment.location_id)
    refund = svc.create_refund(ctx, payment, body, approver)
    ctx.db.refresh(payment)
    return {"refund": RefundOut.model_validate(refund), **_result(ctx, payment)}


@router.post("/refunds/{refund_id}/sync")
def sync_refund(refund_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    refund = get_or_404(ctx.db, Refund, refund_id, "Refund")
    payment = _payment(ctx, refund.payment_id)
    if refund.state == RefundState.PENDING and payment.method != PaymentMethod.CASH:
        provider = require_provider()
        _provider_call(lambda: svc.sync_refund(svc.Actor(ctx.db, source="reconcile", ctx=ctx), refund, provider))
        ctx.db.commit()
    ctx.db.refresh(payment)
    return {"refund": RefundOut.model_validate(refund), **_result(ctx, payment)}


# ======================= transaction history & reconciliation =======================
@router.get("/payments", response_model=TransactionPage)
def list_payments(
    location_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    method: PaymentMethod | None = None,
    state: list[PaymentState] = Query(default=[]),
    order_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: Ctx = Depends(require(P.PAYMENTS_VIEW)),
):
    p = ctx.principal
    q = select(Payment)
    if p.scope == "pos":
        q = q.where(Payment.location_id == p.location_id)
    elif location_id:
        p.require_location(location_id)
        q = q.where(Payment.location_id == location_id)
    elif not p.all_locations:
        q = q.where(Payment.location_id.in_(p.location_ids or [uuid.UUID(int=0)]))
    if since:
        q = q.where(Payment.created_at >= since)
    if until:
        q = q.where(Payment.created_at < until)
    if method:
        q = q.where(Payment.method == method)
    if state:
        q = q.where(Payment.state.in_(state))
    if order_id:
        q = q.where(Payment.order_id == order_id)
    sub = q.subquery()
    total = ctx.db.scalar(select(func.count()).select_from(sub))
    ok = select(sub).where(sub.c.state == PaymentState.SUCCEEDED.value).subquery()
    sums = ctx.db.execute(select(func.coalesce(func.sum(ok.c.amount_cents), 0), func.coalesce(func.sum(ok.c.tip_cents), 0),
                                 func.coalesce(func.sum(ok.c.refunded_cents), 0))).one()
    rows = ctx.db.scalars(q.order_by(Payment.created_at.desc()).limit(limit).offset(offset)).all()
    numbers = dict(ctx.db.execute(select(Order.id, Order.order_number).where(
        Order.id.in_({r.order_id for r in rows} or {uuid.UUID(int=0)}))).all())
    names = {e.id: e.display_name or f"{e.first_name} {e.last_name}".strip() for e in ctx.db.scalars(
        select(Employee).where(Employee.id.in_({r.employee_id for r in rows if r.employee_id} or {uuid.UUID(int=0)})))}
    items = [TransactionOut.model_validate(r).model_copy(update={
        "order_number": numbers.get(r.order_id, 0), "employee_name": names.get(r.employee_id)}) for r in rows]
    return TransactionPage(items=items, total=total, totals={
        "amount_cents": int(sums[0]), "tip_cents": int(sums[1]), "refunded_cents": int(sums[2])})


@router.get("/payments/{payment_id}", response_model=TransactionOut)
def get_payment(payment_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    p = _payment(ctx, payment_id)
    order = ctx.db.get(Order, p.order_id)
    return TransactionOut.model_validate(p).model_copy(update={"order_number": order.order_number})


@router.get("/payments/{payment_id}/events")
def payment_events(payment_id: uuid.UUID, ctx: Ctx = Depends(require(P.PAYMENTS_VIEW))):
    from app.models import PaymentEvent

    _payment(ctx, payment_id)
    return [{"kind": e.kind, "state_from": e.state_from, "state_to": e.state_to, "amount_cents": e.amount_cents,
             "source": e.source, "employee_id": e.employee_id, "data": e.data, "created_at": e.created_at}
            for e in ctx.db.scalars(select(PaymentEvent).where(PaymentEvent.payment_id == payment_id)
                                    .order_by(PaymentEvent.created_at))]


@router.post("/payments/reconcile")
def reconcile(location_id: uuid.UUID, ctx: Ctx = Depends(require(P.PAYMENTS_MANAGE))):
    """Re-check in-flight card payments and pending refunds at a location with the provider."""
    ctx.principal.require_location(location_id)
    provider = require_provider()
    out = _provider_call(lambda: svc.reconcile_location(svc.Actor(ctx.db, source="reconcile", ctx=ctx),
                                                         location_id, provider))
    ctx.db.commit()
    return out


@router.get("/orders/{order_id}/receipt")
def order_receipt(order_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    order = orders.load(ctx, order_id)
    data = svc.receipt(ctx.db, order)
    ctx.db.commit()
    return data


# ======================= webhooks =======================
@router.post("/webhooks/stripe", include_in_schema=False)
async def stripe_webhook(request: Request):
    """Connect webhook endpoint. The signature is verified; the event is only a hint: each
    affected object is re-read from Stripe before anything changes."""
    provider = get_provider()
    if provider is None:
        raise NotFound("Not configured")
    payload = await request.body()
    try:
        event = provider.verify_webhook(payload, request.headers.get("stripe-signature", ""))
    except ProviderError as e:
        raise AppError(e.message, code=e.code or "invalid_signature") from e
    process_event(provider, event)
    return {"received": True}


def process_event(provider, event: dict) -> str:
    """Handle one verified event. Returns processed | duplicate | ignored | failed."""
    evt_id, etype, account = event["id"], event["type"], event.get("account")
    obj = (event.get("data") or {}).get("object") or {}
    db = SessionLocal()
    try:
        inserted = db.execute(pg_insert(WebhookEvent).values(
            id=evt_id, provider=provider.code, type=etype, account=account, livemode=bool(event.get("livemode")))
            .on_conflict_do_nothing().returning(WebhookEvent.id)).scalar()
        db.commit()
        if inserted is None:
            prev = db.get(WebhookEvent, evt_id)
            if prev is not None and prev.status in ("processed", "ignored"):
                return "duplicate"

        def tenant_for(kind: str, ref: str | None):
            if not ref:
                return None
            return db.execute(text("SELECT payments_resolve_tenant(:k, :r)"), {"k": kind, "r": ref}).scalar()

        status = "ignored"
        if etype.startswith("payment_intent."):
            status = _with_tenant(db, tenant_for("payment", obj.get("id")), lambda: _sync_payment_ref(
                db, provider, obj.get("id"), evt_id))
        elif etype.startswith("terminal.reader.action"):
            status = _with_tenant(db, tenant_for("reader", obj.get("id")), lambda: _sync_reader_action(
                db, provider, obj, evt_id))
        elif etype.startswith("refund.") or etype == "charge.refund.updated":
            status = _with_tenant(db, tenant_for("refund", obj.get("id")), lambda: _sync_refund_ref(
                db, provider, obj.get("id"), evt_id))
        elif etype == "account.updated":
            acct = obj.get("id") or account
            status = _with_tenant(db, tenant_for("account", acct), lambda: _sync_account(db, provider, acct))
        row = db.get(WebhookEvent, evt_id)
        row.status, row.processed_at = status, utcnow()
        db.commit()
        return status
    except Exception as e:  # recorded; Stripe retries failed deliveries
        db.rollback()
        log.exception("webhook %s failed", evt_id)
        row = db.get(WebhookEvent, evt_id)
        if row is not None:
            row.status, row.error = "failed", str(e)[:1000]
            db.commit()
        raise
    finally:
        db.close()


def _with_tenant(db, tenant_id, fn) -> str:
    if tenant_id is None:
        return "ignored"
    db.commit()
    set_tenant(db, tenant_id)
    fn()
    db.commit()
    db.info.pop("tenant_id", None)
    return "processed"


def _sync_payment_ref(db, provider, ref: str, evt_id: str) -> None:
    p = db.scalar(select(Payment).where(Payment.provider_ref == ref))
    if p is not None:
        svc.sync_payment(svc.Actor(db, source="webhook", provider_event_id=evt_id), p, provider)


def _sync_reader_action(db, provider, reader_obj: dict, evt_id: str) -> None:
    action = reader_obj.get("action") or {}
    sub = action.get(action.get("type") or "", {}) or {}
    pi = sub.get("payment_intent")
    pi = pi if isinstance(pi, str) else (pi or {}).get("id")
    actor = svc.Actor(db, source="webhook", provider_event_id=evt_id)
    if action.get("type") == "process_payment_intent" and pi:
        _sync_payment_ref(db, provider, pi, evt_id)
    elif action.get("type") == "refund_payment":
        r = db.scalar(select(TerminalReader).where(TerminalReader.provider_reader_id == reader_obj.get("id")))
        if r is not None:
            for refund in db.scalars(select(Refund).where(Refund.reader_id == r.id,
                                                          Refund.state == RefundState.PENDING)).all():
                svc.sync_refund(actor, refund, provider)


def _sync_refund_ref(db, provider, ref: str, evt_id: str) -> None:
    r = db.scalar(select(Refund).where(Refund.provider_ref == ref))
    if r is not None:
        svc.sync_refund(svc.Actor(db, source="webhook", provider_event_id=evt_id), r, provider)


def _sync_account(db, provider, acct: str) -> None:
    m = db.scalar(select(MerchantAccount).where(MerchantAccount.provider_account_id == acct))
    if m is not None:
        before = m.status
        svc.apply_account_info(m, provider.retrieve_account(acct))
        if m.status != before:
            from app.core.audit import record
            record(db, "merchant_account.updated", entity_type="merchant_account", entity_id=m.id,
                   data={"status": [before.value, m.status.value], "source": "webhook"})


__all__ = ["router", "process_event", "MerchantStatus"]
