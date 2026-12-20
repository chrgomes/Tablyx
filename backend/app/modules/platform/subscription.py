"""The restaurant's own view of its plan and billing (Phases 8a and 8b): plan, limits and usage, features, the plans
it could move to, its billing state (trial days left, past due, read-only), its Tablyx invoices, and paying through
Stripe Checkout and the Stripe customer portal (test mode until the Stripe hold lifts)."""
from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import select

from app.core.config import get_settings
from app.core.deps import Ctx, get_ctx, require
from app.core.errors import AppError, Conflict
from app.core.permissions import P
from app.core.schemas import Schema
from app.models import Employee, Plan, Tenant
from app.modules.platform import billing, billing_stripe, entitlements
from app.modules.platform.auth import record
from app.modules.platform.plans import FEATURES

router = APIRouter(tags=["subscription"])
manage = require(P.SUBSCRIPTION_MANAGE)


@router.get("/subscription")
def subscription(ctx: Ctx = Depends(get_ctx)):
    tenant = ctx.db.get(Tenant, ctx.tenant_id)
    ent = entitlements.load(ctx.db, tenant)
    plans = ctx.db.scalars(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort_order)).all()
    st = billing.status_for(ctx.db, tenant)
    amount, desc = billing.plan_amount(ctx.db, tenant)
    province = billing.province_of(ctx.db, billing.get_sub(ctx.db, tenant.id))
    return {
        **ent.as_dict(), "status": tenant.status.value, "beta_until": tenant.beta_until,
        "feature_labels": {c: label for c, (label, _) in FEATURES.items()},
        "plans": [{"code": p.code, "name": p.name, "description": p.description, "price_cents": p.price_cents,
                   "extra_location_price_cents": p.extra_location_price_cents,
                   "included_locations": p.included_locations, "max_locations": p.max_locations,
                   "max_devices": p.max_devices, "devices_per_location": p.devices_per_location,
                   "max_staff": p.max_staff, "features": p.features, "current": p.code == tenant.plan_code,
                   "online_payment": bool(p.stripe_price_id)}
                  for p in plans],
        "billing": {**st.as_dict(), "monthly_cents": amount, "monthly_description": desc, "province": province,
                    "taxes": billing.taxes(province, amount), "online_payment": billing_stripe.get_client() is not None,
                    "test_mode": bool(get_settings().stripe_test_mode)},
    }


@router.get("/subscription/invoices")
def my_invoices(ctx: Ctx = Depends(manage)):
    return [billing.invoice_out(i) for i in billing.invoices(ctx.db)]


class CheckoutIn(Schema):
    plan_code: str | None = Field(default=None, max_length=40)  # move to this plan first (an active one)


def _return_url(path: str) -> str:
    return get_settings().public_app_url.rstrip("/") + path


@router.post("/subscription/checkout")
def checkout(body: CheckoutIn, ctx: Ctx = Depends(manage)):
    """Start Stripe Checkout for the plan (Tablyx never sees the card). Returns the Stripe page to open."""
    client = billing_stripe.require_client()
    tenant = ctx.db.get(Tenant, ctx.tenant_id, with_for_update=True)
    sub = billing.ensure_sub(ctx.db, tenant)
    if sub.stripe_subscription_id:
        raise Conflict("You already pay through Stripe: change your plan or card in the billing portal",
                       code="already_subscribed")
    if body.plan_code and body.plan_code != tenant.plan_code:
        plan = ctx.db.get(Plan, body.plan_code)
        if plan is None or not plan.is_active:
            raise AppError("This plan is not available", code="plan_unavailable")
        old, tenant.plan_code = tenant.plan_code, plan.code  # a smaller plan removes nothing (8a)
        record(ctx.db, "billing.plan_chosen", tenant_id=tenant.id, actor_name=_who(ctx),
               data={"from": old, "to": plan.code})
        ctx.db.flush()
    items = billing_stripe.plan_items(ctx.db, tenant)
    if not sub.stripe_customer_id:
        sub.stripe_customer_id = client.customer(tenant=tenant, email=ctx.principal.employee.email)
    url = client.checkout(customer=sub.stripe_customer_id, items=items, tenant_id=tenant.id,
                          success_url=_return_url("/admin/billing?checkout=done"),
                          cancel_url=_return_url("/admin/billing?checkout=cancelled"))
    ctx.db.commit()
    return {"url": url}


@router.post("/subscription/portal")
def portal(ctx: Ctx = Depends(manage)):
    """The Stripe customer portal: card, plan, invoices, cancel."""
    client = billing_stripe.require_client()
    sub = billing.get_sub(ctx.db, ctx.tenant_id)
    if sub is None or not sub.stripe_customer_id:
        raise Conflict("Choose a plan first", code="no_stripe_customer")
    url = client.portal(customer=sub.stripe_customer_id, return_url=_return_url("/admin/billing"))
    ctx.db.rollback()
    return {"url": url}


def _who(ctx: Ctx) -> str:
    e: Employee | None = ctx.principal.employee
    return f"{e.first_name} {e.last_name or ''}".strip() + " (restaurant)" if e else "restaurant"
