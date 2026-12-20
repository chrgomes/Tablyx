"""Billing in the platform portal (Phase 8b): Tablyx's invoices across tenants; per tenant, make an invoice, mark it
paid by hand (e-transfer, cheque), void it, extend or shorten a trial; sync plans to Stripe. Every change is audited,
and a reason or reference is required."""
import uuid
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import select, text

from app.core.errors import AppError, Conflict, NotFound
from app.core.schemas import Schema
from app.models import Plan, SubscriptionInvoice
from app.modules.platform import billing, billing_stripe
from app.modules.platform.auth import PlatformCtx, platform
from app.modules.platform.router import _bind, billing_detail

router = APIRouter(prefix="/platform", tags=["platform"])
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)]
Method = Literal["etransfer", "cheque", "card", "other"]


@router.get("/invoices")
def list_invoices(status: Literal["open", "paid", "void", "uncollectible"] | None = None,
                  limit: int = Query(default=200, ge=1, le=500), ctx: PlatformCtx = Depends(platform("tenants.view"))):
    rows = ctx.db.execute(text("SELECT * FROM platform_invoices(:s, :n)"), {"s": status, "n": limit}).mappings().all()
    ctx.db.rollback()
    return [dict(r) for r in rows]


class VoidIn(Schema):
    reason: Reason


class PaidIn(Schema):
    method: Method
    reference: str = Field(min_length=2, max_length=120)  # e-transfer confirmation, cheque number
    paid_on: date | None = None


class InvoiceIn(Schema):
    period_start: date
    period_end: date | None = None  # default: one month from the start, less a day
    subtotal_cents: int | None = Field(default=None, ge=0, le=10_000_000)  # default: the plan's monthly price
    description: str | None = Field(default=None, max_length=300)
    paid: PaidIn | None = None  # record the payment at the same time

    @model_validator(mode="after")
    def _check(self):  # noqa: ANN202
        if self.period_end is not None and self.period_end < self.period_start:
            raise ValueError("The period ends before it starts")
        return self


def _month_end(start: date) -> date:
    """The day before the same day next month (31 January: to the end of February)."""
    y, m = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
    first_after = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
    return min(date(y, m, 1) + timedelta(days=start.day - 1), first_after) - timedelta(days=1)


def _detail_out(ctx: PlatformCtx, tenant) -> dict:  # noqa: ANN001
    return {"billing": billing_detail(ctx.db, tenant),
            "invoices": [billing.invoice_out(i) for i in billing.invoices(ctx.db, 50)]}


@router.post("/tenants/{tenant_id}/invoices", status_code=201)
def create_invoice(tenant_id: uuid.UUID, body: InvoiceIn, ctx: PlatformCtx = Depends(platform("billing.manage"))):
    tenant = _bind(ctx, tenant_id, lock=True)
    sub = billing.ensure_sub(ctx.db, tenant)
    amount, desc = billing.plan_amount(ctx.db, tenant)
    end = body.period_end or _month_end(body.period_start)
    inv = billing.create_invoice(
        ctx.db, tenant, sub, period_start=body.period_start, period_end=end,
        subtotal_cents=amount if body.subtotal_cents is None else body.subtotal_cents,
        description=body.description or desc, created_by_name=ctx.user.name)
    ctx.audit("billing.invoice_created", tenant_id=tenant.id,
              data={"invoice": inv.number, "total_cents": inv.total_cents, "period_end": inv.period_end.isoformat()})
    if body.paid:
        _pay(ctx, tenant, sub, inv, body.paid)
    out = {"invoice": billing.invoice_out(inv), **_detail_out(ctx, tenant)}
    ctx.db.commit()
    return out


def _pay(ctx: PlatformCtx, tenant, sub, inv: SubscriptionInvoice, body: PaidIn) -> None:  # noqa: ANN001
    before = billing.status(tenant, sub).state
    paid_at = billing._day_start(body.paid_on) if body.paid_on else None
    billing.mark_paid(tenant, sub, inv, method=body.method, reference=body.reference.strip(), paid_at=paid_at)
    ctx.audit("billing.marked_paid", tenant_id=tenant.id, reason=body.reference.strip(),
              data={"invoice": inv.number, "method": body.method, "total_cents": inv.total_cents, "from": before,
                    "paid_through": sub.paid_through.isoformat() if sub.paid_through else None})


def _invoice(ctx: PlatformCtx, invoice_id: uuid.UUID) -> SubscriptionInvoice:
    inv = ctx.db.scalar(select(SubscriptionInvoice).where(SubscriptionInvoice.id == invoice_id).with_for_update())
    if inv is None:
        raise NotFound("Invoice not found")
    return inv


@router.post("/tenants/{tenant_id}/invoices/{invoice_id}/paid")
def mark_paid(tenant_id: uuid.UUID, invoice_id: uuid.UUID, body: PaidIn,
              ctx: PlatformCtx = Depends(platform("billing.manage"))):
    tenant = _bind(ctx, tenant_id, lock=True)
    sub = billing.ensure_sub(ctx.db, tenant)
    inv = _invoice(ctx, invoice_id)
    if inv.status != "open":
        raise Conflict(f"This invoice is {inv.status}", code="invoice_not_open")
    if inv.stripe_invoice_id:
        raise Conflict("This invoice is collected by Stripe", code="invoice_on_stripe")
    _pay(ctx, tenant, sub, inv, body)
    out = {"invoice": billing.invoice_out(inv), **_detail_out(ctx, tenant)}
    ctx.db.commit()
    return out


@router.post("/tenants/{tenant_id}/invoices/{invoice_id}/void")
def void_invoice(tenant_id: uuid.UUID, invoice_id: uuid.UUID, body: VoidIn,
                 ctx: PlatformCtx = Depends(platform("billing.manage"))):
    tenant = _bind(ctx, tenant_id)
    inv = _invoice(ctx, invoice_id)
    if inv.status != "open" or inv.stripe_invoice_id:
        raise Conflict("Only an open invoice made here can be voided", code="invoice_not_open")
    inv.status, inv.void_reason = "void", body.reason
    ctx.audit("billing.invoice_voided", tenant_id=tenant.id, reason=body.reason, data={"invoice": inv.number})
    out = {"invoice": billing.invoice_out(inv), **_detail_out(ctx, tenant)}
    ctx.db.commit()
    return out


class TrialIn(Schema):
    trial_ends_on: date  # the trial runs to the end of this day (UTC)
    reason: Reason


@router.post("/tenants/{tenant_id}/trial")
def set_trial(tenant_id: uuid.UUID, body: TrialIn, ctx: PlatformCtx = Depends(platform("billing.manage"))):
    """Extend (or shorten) a trial. A tenant made read-only by its trial ending goes back to its trial."""
    tenant = _bind(ctx, tenant_id, lock=True)
    sub = billing.ensure_sub(ctx.db, tenant)
    if sub.state not in ("trialing", "read_only") or sub.state == "read_only" and sub.read_only_reason != "trial_ended":
        raise Conflict("Only a trial can be extended", code="not_on_trial")
    if body.trial_ends_on < date.today() or body.trial_ends_on > date.today() + timedelta(days=365):
        raise AppError("Choose a date from today to a year ahead", code="invalid_date")
    old = sub.trial_ends_at
    sub.trial_ends_at = billing._day_start(body.trial_ends_on + timedelta(days=1))
    billing._set(sub, "trialing")
    ctx.audit("billing.trial_changed", tenant_id=tenant.id, reason=body.reason,
              data={"from": old.isoformat() if old else None, "to": body.trial_ends_on.isoformat()})
    out = _detail_out(ctx, tenant)
    ctx.db.commit()
    return out


class ProvinceIn(Schema):
    province: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
    reason: Reason


@router.post("/tenants/{tenant_id}/billing-province")
def set_province(tenant_id: uuid.UUID, body: ProvinceIn, ctx: PlatformCtx = Depends(platform("billing.manage"))):
    """Where GST/HST is charged (defaults to the first location's province). New invoices use it."""
    if body.province not in billing.GST_HST_BPS:
        raise AppError("Unknown province or territory", code="invalid_province")
    tenant = _bind(ctx, tenant_id, lock=True)
    sub = billing.ensure_sub(ctx.db, tenant)
    old, sub.billing_province = sub.billing_province, body.province
    ctx.audit("billing.province_changed", tenant_id=tenant.id, reason=body.reason,
              data={"from": old, "to": body.province})
    out = _detail_out(ctx, tenant)
    ctx.db.commit()
    return out


@router.post("/plans/{code}/stripe-sync")
def sync_plan(code: str, ctx: PlatformCtx = Depends(platform("plans.manage"))):
    """Make (or update) the plan's Stripe product and prices, so restaurants can pay for it online."""
    client = billing_stripe.require_client()
    plan = ctx.db.get(Plan, code, with_for_update=True)
    if plan is None:
        raise NotFound("Plan not found")
    plan.stripe_product_id, plan.stripe_price_id, plan.stripe_extra_location_price_id = client.sync_plan(plan)
    ctx.audit("billing.plan_synced", data={"plan": plan.code, "price": plan.stripe_price_id,
                                           "extra_location_price": plan.stripe_extra_location_price_id})
    ctx.db.commit()
    return {"code": plan.code, "stripe_product_id": plan.stripe_product_id, "stripe_price_id": plan.stripe_price_id,
            "stripe_extra_location_price_id": plan.stripe_extra_location_price_id}
