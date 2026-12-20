"""Stripe Billing for Tablyx's own subscriptions (Phase 8b), on Tablyx's Stripe account (not the restaurants'
Connect accounts). Built against Stripe test mode; it is not tried against a live account until the Stripe hold
lifts.

* Each plan syncs to a Stripe product with a monthly price (and a per-location price for extra locations).
* The owner subscribes through Stripe Checkout and manages the card in the Stripe customer portal. Card details never
  reach Tablyx.
* Webhooks (``/billing/stripe/webhook``) move the tenant between states. Each is signature-checked with its own
  signing secret and recorded once in ``billing_events``; replays and older events do not undo newer ones.
"""
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import stripe
from fastapi import APIRouter, Request
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.config import get_settings
from app.core.db import SessionLocal, set_tenant
from app.core.errors import AppError, NotFound
from app.models import BillingEvent, Plan, SubscriptionInvoice, Tenant, TenantSubscription
from app.modules.platform import billing

log = logging.getLogger(__name__)


class BillingUnavailable(AppError):
    status_code = 409

    def __init__(self) -> None:
        super().__init__("Online payment is not set up yet. Tablyx will send you an invoice to pay by e-transfer.",
                         code="billing_unavailable")


def _d(obj: Any) -> dict:
    if obj is None:
        return {}
    return obj.to_dict() if hasattr(obj, "to_dict") else dict(obj)


class StripeBilling:
    """The few Stripe Billing calls Tablyx makes. Tests replace it (``set_client``)."""

    def __init__(self, secret_key: str, *, api_version: str | None = None, ca_bundle: str | None = None):
        if ca_bundle:
            stripe.ca_bundle_path = ca_bundle
        self.client = stripe.StripeClient(secret_key, stripe_version=api_version, max_network_retries=2)
        self.test_mode = not secret_key.startswith(("sk_live_", "rk_live_"))

    def sync_plan(self, plan: Plan) -> tuple[str, str, str | None]:
        """Product and prices for a plan. Prices cannot change in Stripe: a new price is made when the amount
        changed, and new subscriptions use it (existing ones keep theirs until changed)."""
        c = self.client
        product = plan.stripe_product_id
        if product:
            c.products.update(product, {"name": f"Tablyx {plan.name}", "active": plan.is_active})
        else:
            product = _d(c.products.create({"name": f"Tablyx {plan.name}", "metadata": {"plan_code": plan.code}}))["id"]

        def price(current: str | None, cents: int, kind: str) -> str:
            if current:
                p = _d(c.prices.retrieve(current))
                if p.get("unit_amount") == cents and p.get("active"):
                    return current
                c.prices.update(current, {"active": False})
            return _d(c.prices.create({
                "product": product, "currency": "cad", "unit_amount": cents, "recurring": {"interval": "month"},
                "metadata": {"plan_code": plan.code, "kind": kind}}))["id"]

        base = price(plan.stripe_price_id, plan.price_cents, "base")
        extra = (price(plan.stripe_extra_location_price_id, plan.extra_location_price_cents, "extra_location")
                 if plan.extra_location_price_cents else None)
        return product, base, extra

    def customer(self, *, tenant: Tenant, email: str | None) -> str:
        return _d(self.client.customers.create({"name": tenant.name, "email": email or None,
                                                "metadata": {"tenant_id": str(tenant.id)}}))["id"]

    def checkout(self, *, customer: str, items: list[tuple[str, int]], tenant_id: uuid.UUID, success_url: str,
                 cancel_url: str) -> str:
        s = self.client.checkout.sessions.create({
            "mode": "subscription", "customer": customer, "client_reference_id": str(tenant_id),
            "line_items": [{"price": p, "quantity": q} for p, q in items],
            "subscription_data": {"metadata": {"tenant_id": str(tenant_id)}},
            "success_url": success_url, "cancel_url": cancel_url})
        return _d(s)["url"]

    def portal(self, *, customer: str, return_url: str) -> str:
        return _d(self.client.billing_portal.sessions.create({"customer": customer, "return_url": return_url}))["url"]


_client: StripeBilling | None = None
_override: StripeBilling | None = None


def set_client(c: StripeBilling | None) -> None:
    """For tests: use this client instead of the real one."""
    global _override
    _override = c


def get_client() -> StripeBilling | None:
    global _client
    if _override is not None:
        return _override
    s = get_settings()
    if not s.stripe_secret_key:
        return None
    if _client is None:
        _client = StripeBilling(s.stripe_secret_key, api_version=s.stripe_api_version, ca_bundle=s.stripe_ca_bundle)
    return _client


def require_client() -> StripeBilling:
    c = get_client()
    if c is None:
        raise BillingUnavailable()
    return c


# ======================= webhooks =======================
router = APIRouter(tags=["billing"])


@router.post("/billing/stripe/webhook", include_in_schema=False)
async def billing_webhook(request: Request):
    secret = get_settings().stripe_billing_webhook_secret
    if not secret:
        raise NotFound("Not configured")
    payload = await request.body()
    try:
        event = _d(stripe.Webhook.construct_event(payload, request.headers.get("stripe-signature", ""), secret))
    except (ValueError, stripe.SignatureVerificationError) as e:
        raise AppError("Invalid webhook signature", code="invalid_signature") from e
    return {"received": True, "result": process_event(event)}


def _ts(v: Any) -> datetime | None:
    return datetime.fromtimestamp(int(v), UTC) if v else None


def _uuid(v: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


def _tenant_for(db, obj: dict) -> uuid.UUID | None:
    tid = _uuid((obj.get("metadata") or {}).get("tenant_id")) or _uuid(obj.get("client_reference_id"))
    if tid is None:
        sub_details = (obj.get("subscription_details") or {}).get("metadata") or {}
        tid = _uuid(sub_details.get("tenant_id"))
    customer = obj.get("customer")
    if isinstance(customer, dict):
        customer = customer.get("id")
    if tid is None and customer:
        tid = db.execute(text("SELECT billing_resolve_tenant(:c)"), {"c": customer}).scalar()
    return tid  # checked once the session is bound to it (tenants has row-level security)


def process_event(event: dict) -> str:
    """Apply one verified event. Returns processed | duplicate | ignored | failed."""
    evt_id, etype = event["id"], event["type"]
    obj = (event.get("data") or {}).get("object") or {}
    created = _ts(event.get("created"))
    db = SessionLocal()
    try:
        inserted = db.execute(pg_insert(BillingEvent).values(
            id=evt_id, type=etype, livemode=bool(event.get("livemode")), event_created_at=created)
            .on_conflict_do_nothing().returning(BillingEvent.id)).scalar()
        db.commit()
        if inserted is None:
            prev = db.get(BillingEvent, evt_id)
            if prev is not None and prev.status in ("processed", "ignored"):
                return "duplicate"
        tid = _tenant_for(db, obj)
        db.commit()
        status = "ignored"
        if tid is not None:
            set_tenant(db, tid)
            tenant = db.get(Tenant, tid)
            if tenant is not None:
                status = _apply(db, tenant, etype, obj, created) or "ignored"
                db.commit()
            db.info.pop("tenant_id", None)
        row = db.get(BillingEvent, evt_id)
        row.status, row.processed_at = status, billing.now()
        row.tenant_id = tid if status == "processed" else None
        db.commit()
        return status
    except Exception as e:  # recorded; Stripe retries failed deliveries
        db.rollback()
        log.exception("billing webhook %s failed", evt_id)
        row = db.get(BillingEvent, evt_id)
        if row is not None:
            row.status, row.error = "failed", str(e)[:1000]
            db.commit()
        raise
    finally:
        db.close()


def _audit(db, tenant: Tenant, action: str, data: dict | None = None) -> None:
    from app.modules.platform.auth import record

    record(db, action, tenant_id=tenant.id, actor_name="Stripe", data=data)


def _apply(db, tenant: Tenant, etype: str, obj: dict, created: datetime | None) -> str | None:
    sub = billing.ensure_sub(db, tenant)
    stale = created is not None and sub.last_stripe_event_at is not None and created < sub.last_stripe_event_at

    if etype == "checkout.session.completed":
        if obj.get("mode") != "subscription":
            return None
        sub.stripe_customer_id = sub.stripe_customer_id or obj.get("customer")
        sub.stripe_subscription_id = obj.get("subscription") or sub.stripe_subscription_id
        _audit(db, tenant, "billing.checkout_completed", {"subscription": obj.get("subscription")})
        return "processed"

    if etype.startswith("invoice."):
        inv = _upsert_invoice(db, tenant, sub, obj)
        if stale:
            return "processed"
        if etype == "invoice.paid":
            billing.activate(tenant, sub)
            _audit(db, tenant, "billing.invoice_paid", {"invoice": inv.number, "total_cents": inv.total_cents})
        elif etype == "invoice.payment_failed":
            billing.payment_failed(sub, created)
            _audit(db, tenant, "billing.payment_failed", {"invoice": inv.number})
            billing._email(db, "payment_failed", "Your Tablyx payment did not go through",
                           f"We could not take the payment for invoice {inv.number}. Please update your card within "
                           f"{billing.GRACE_DAYS} days to keep taking orders: {billing._app_url('/admin/billing')}")
        _mark(sub, created)
        return "processed"

    if etype in ("customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted"):
        if stale:
            return "ignored"
        sub.stripe_customer_id = sub.stripe_customer_id or obj.get("customer")
        sid, st = obj.get("id"), obj.get("status")
        items = ((obj.get("items") or {}).get("data") or [])
        period_end = obj.get("current_period_end") or (items[0].get("current_period_end") if items else None)
        sub.current_period_end = _ts(period_end)
        sub.cancel_at_period_end = bool(obj.get("cancel_at_period_end"))
        sub.stripe_status = st
        if etype == "customer.subscription.deleted" or st in ("canceled", "incomplete_expired"):
            if sub.stripe_subscription_id in (None, sid):
                sub.stripe_subscription_id = None
                billing.make_read_only(sub, "subscription_ended")
                _audit(db, tenant, "billing.subscription_ended", {"subscription": sid})
        else:
            sub.stripe_subscription_id = sid
            _plan_from_items(db, tenant, items)
            if st == "active":
                billing.activate(tenant, sub)
            elif st == "past_due":
                billing.payment_failed(sub, created)
            elif st in ("unpaid", "paused"):
                billing.make_read_only(sub, "payment_failed")
        _mark(sub, created)
        return "processed"
    return None


def _mark(sub: TenantSubscription, created: datetime | None) -> None:
    if created is not None and (sub.last_stripe_event_at is None or created > sub.last_stripe_event_at):
        sub.last_stripe_event_at = created


def _plan_from_items(db, tenant: Tenant, items: list[dict]) -> None:
    """A plan change made in the Stripe portal follows the subscription's price."""
    for it in items:
        price = it.get("price") or {}
        pid = price.get("id") if isinstance(price, dict) else price
        plan = db.scalar(select(Plan).where(Plan.stripe_price_id == pid)) if pid else None
        if plan is not None and plan.code != tenant.plan_code:
            old, tenant.plan_code = tenant.plan_code, plan.code
            _audit(db, tenant, "billing.plan_changed", {"from": old, "to": plan.code})
            return


def _upsert_invoice(db, tenant: Tenant, sub: TenantSubscription, obj: dict) -> SubscriptionInvoice:
    sid = obj.get("id")
    inv = db.scalar(select(SubscriptionInvoice).where(SubscriptionInvoice.stripe_invoice_id == sid))
    lines = ((obj.get("lines") or {}).get("data") or [])
    period = (lines[0].get("period") or {}) if lines else {}
    start = _ts(period.get("start") or obj.get("period_start")) or billing.now()
    end = _ts(period.get("end") or obj.get("period_end")) or start
    subtotal = obj.get("subtotal_excluding_tax") or obj.get("subtotal") or 0
    total = obj.get("total") or 0
    tax = total - subtotal if total >= subtotal else 0
    status = {"paid": "paid", "void": "void", "uncollectible": "uncollectible"}.get(obj.get("status"), "open")
    if inv is None:
        inv = SubscriptionInvoice(tenant_id=tenant.id, number=billing.next_number(db), stripe_invoice_id=sid,
                                  created_by_name="Stripe", plan_code=tenant.plan_code)
        db.add(inv)
    inv.period_start, inv.period_end = start.date(), max(end.date(), start.date())
    inv.description = (lines[0].get("description") if lines else None) or f"Tablyx {tenant.plan_code} plan"
    inv.subtotal_cents, inv.tax_cents, inv.total_cents = subtotal, tax, total
    inv.tax_lines = [{"name": "Tax", "rate_bps": None, "amount_cents": tax}] if tax else []
    inv.currency = (obj.get("currency") or "cad").upper()
    inv.due_on = _ts(obj.get("due_date")).date() if obj.get("due_date") else inv.period_start
    inv.hosted_url, inv.pdf_url = obj.get("hosted_invoice_url"), obj.get("invoice_pdf")
    if inv.status != "paid" or status == "paid":
        inv.status = status
    if status == "paid":
        paid_at = _ts((obj.get("status_transitions") or {}).get("paid_at"))
        inv.paid_at, inv.paid_via, inv.payment_method = paid_at or billing.now(), "stripe", "card"
    db.flush()
    return inv


def plan_items(db, tenant: Tenant) -> list[tuple[str, int]]:
    """Checkout line items for the tenant's plan: the base price and any extra locations."""
    from sqlalchemy import func

    from app.models import Location

    plan = db.get(Plan, tenant.plan_code)
    if not plan.stripe_price_id:
        raise AppError("This plan is not set up for online payment yet", code="plan_not_synced")
    items = [(plan.stripe_price_id, 1)]
    if plan.included_locations is not None and plan.stripe_extra_location_price_id:
        n = db.scalar(select(func.count()).select_from(Location).where(Location.is_active.is_(True))) or 0
        if n > plan.included_locations:
            items.append((plan.stripe_extra_location_price_id, n - plan.included_locations))
    return items


