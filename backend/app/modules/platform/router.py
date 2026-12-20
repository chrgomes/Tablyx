"""Platform portal API (Phase 8a): tenants, plans, overrides, notes, onboarding, platform staff and the audit log.

The tenant list comes from ``platform_tenant_overview()``, which returns counts and the owner's contact only. Every
action on one tenant binds the session to that tenant first, so the tenant's own rows stay behind row-level security.
"""
import math
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import (
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import set_tenant
from app.core.errors import AppError, Conflict, NotFound
from app.core.schemas import Schema
from app.core.security import hash_password
from app.models import (
    Location,
    Plan,
    PlatformAuditLog,
    PlatformUser,
    Tenant,
    TenantFeedback,
    TenantNote,
    TenantOverride,
)
from app.models.enums import TenantStatus
from app.modules.auth.schemas import RegisterTenantIn
from app.modules.locations.tax_defaults import PROVINCES
from app.modules.platform import billing, entitlements, support, usage
from app.modules.platform.auth import Password, PlatformCtx, platform
from app.modules.platform.plans import FEATURES, LIMIT_KINDS
from app.modules.tenants.service import create_tenant

router = APIRouter(prefix="/platform", tags=["platform"])
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)]
INACTIVE_DAYS = 14
BETA_ENDING_DAYS = 14  # flag beta testers whose free period ends this soon
TRIAL_ENDING_DAYS = 4  # flag trials that end this soon (the first reminder goes out then)
NEAR_LIMIT = 0.8  # flag tenants using this share of a limit (8c)


# ======================= tenants =======================
def _overview(db: Session) -> list:
    rows = db.execute(text("SELECT * FROM platform_tenant_overview()")).all()
    db.rollback()  # nothing else in this transaction; keeps the session clean for a tenant binding
    return rows


def _plans(db: Session) -> dict[str, Plan]:
    return {p.code: p for p in db.scalars(select(Plan))}


def _limits(row, plan: Plan) -> dict[str, int | None]:  # noqa: ANN001
    devices = plan.max_devices
    if devices is None and plan.devices_per_location is not None:
        devices = plan.devices_per_location * max(row.locations, 1)
    base = {"locations": plan.max_locations, "devices": devices, "staff": plan.max_staff}
    extra = {"locations": row.extra_locations, "devices": row.extra_devices, "staff": row.extra_staff}
    return {k: None if base[k] is None else base[k] + int(extra[k]) for k in LIMIT_KINDS}


def _billing_of(row, now: datetime) -> billing.Status:  # noqa: ANN001  (an overview row)
    if row.billing_state is None:
        return billing.status(SimpleNamespace(beta_until=row.beta_until), None, now)
    sub = SimpleNamespace(state=row.billing_state, read_only_reason=row.read_only_reason,
                          trial_ends_at=row.trial_ends_at, grace_ends_at=row.grace_ends_at,
                          paid_through=row.paid_through, current_period_end=None, cancel_at_period_end=False,
                          stripe_subscription_id="stripe" if row.stripe_subscription else None)
    return billing.status(SimpleNamespace(beta_until=row.beta_until), sub, now)


def _flags(row, limits: dict, now: datetime, bill: billing.Status | None = None) -> list[str]:  # noqa: ANN001
    flags = []
    for k in LIMIT_KINDS:
        if limits[k] is not None and getattr(row, k) >= limits[k]:
            flags.append("over_limit" if getattr(row, k) > limits[k] else f"at_{k}_limit")
        elif limits[k] and limits[k] >= 5 and getattr(row, k) >= math.ceil(limits[k] * NEAR_LIMIT):
            flags.append(f"near_{k}_limit")  # 8c: close to a limit (small limits go straight to "at")
    old_enough = row.created_at <= now - timedelta(days=INACTIVE_DAYS)
    if row.status in ("trial", "active") and old_enough and (
            row.last_order_at is None or row.last_order_at < now - timedelta(days=INACTIVE_DAYS)):
        flags.append("inactive")
    if row.beta_until and now.date() <= row.beta_until <= now.date() + timedelta(days=BETA_ENDING_DAYS):
        flags.append("beta_ending")
    if bill is not None and row.status not in ("suspended", "cancelled"):
        if bill.state == "trialing" and bill.days_left is not None and bill.days_left <= TRIAL_ENDING_DAYS:
            flags.append("trial_ending")
        elif bill.state in ("past_due", "read_only"):
            flags.append(bill.state)
    return list(dict.fromkeys(flags))


def _tenant_row(row, plans: dict[str, Plan], now: datetime) -> dict:  # noqa: ANN001
    plan = plans[row.plan_code]
    limits = _limits(row, plan)
    bill = _billing_of(row, now)
    return {
        "id": row.id, "name": row.name, "slug": row.slug, "status": row.status, "plan_code": row.plan_code,
        "plan_name": plan.name, "created_at": row.created_at, "owner_email": row.owner_email,
        "owner_name": row.owner_name,
        "usage": {k: {"used": getattr(row, k), "allowed": limits[k]} for k in LIMIT_KINDS},
        "has_overrides": bool(row.extra_locations or row.extra_devices or row.extra_staff),
        "orders_30d": row.orders_30d, "last_order_at": row.last_order_at, "flags": _flags(row, limits, now, bill),
        "beta_until": row.beta_until,
        "billing": {"state": bill.state, "reason": bill.reason, "days_left": bill.days_left,
                    "trial_ends_at": bill.trial_ends_at, "paid_through": bill.paid_through, "stripe": bill.stripe},
    }


@router.get("/overview")
def overview(ctx: PlatformCtx = Depends(platform("tenants.view"))):
    """Counts for the portal home page."""
    now = datetime.now(UTC)
    plans = _plans(ctx.db)
    rows = [_tenant_row(r, plans, now) for r in _overview(ctx.db)]
    by_status = {s.value: 0 for s in TenantStatus}
    by_plan = {code: 0 for code in plans}
    by_billing = {s: 0 for s in ("beta", "trialing", "active", "past_due", "read_only")}
    for r in rows:
        if r["status"] not in ("suspended", "cancelled"):
            by_billing[r["billing"]["state"]] += 1
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
        by_plan[r["plan_code"]] += 1
    attention = [r for r in rows if r["flags"]]
    open_feedback = ctx.db.scalar(text("SELECT count(*) FROM platform_feedback(true, 500)"))
    ctx.db.rollback()
    return {"tenants": len(rows), "by_status": by_status, "by_plan": by_plan, "by_billing": by_billing,
            "attention": len(attention),
            "beta": sum(1 for r in rows if r["beta_until"] and r["beta_until"] >= now.date()),
            "open_feedback": open_feedback,
            "attention_tenants": sorted(attention, key=lambda r: r["name"].lower())[:10]}


@router.get("/tenants")
def list_tenants(q: str | None = Query(default=None, max_length=120), status: str | None = None,
                 plan: str | None = None, attention: bool = False, beta: bool = False,
                 billing_state: str | None = Query(default=None, alias="billing"),
                 ctx: PlatformCtx = Depends(platform("tenants.view"))):
    now = datetime.now(UTC)
    plans = _plans(ctx.db)
    out = []
    needle = (q or "").strip().lower()
    for r in _overview(ctx.db):
        if status and r.status != status or plan and r.plan_code != plan:
            continue
        if needle and needle not in " ".join(filter(None, (r.name, r.slug, r.owner_email, r.owner_name))).lower():
            continue
        row = _tenant_row(r, plans, now)
        if attention and not row["flags"] or beta and not row["beta_until"]:
            continue
        if billing_state and row["billing"]["state"] != billing_state:
            continue
        out.append(row)
    return sorted(out, key=lambda r: r["name"].lower())


def _bind(ctx: PlatformCtx, tenant_id: uuid.UUID, *, lock: bool = False) -> Tenant:
    set_tenant(ctx.db, tenant_id)
    tenant = ctx.db.get(Tenant, tenant_id, with_for_update=lock)
    if tenant is None:
        raise NotFound("Tenant not found")
    return tenant


def _override_out(o: TenantOverride, today: date) -> dict:
    active = o.ended_at is None and (o.ends_on is None or o.ends_on >= today)
    return {"id": o.id, "kind": o.kind, "amount": o.amount, "feature": o.feature, "ends_on": o.ends_on,
            "reason": o.reason, "created_at": o.created_at, "ended_at": o.ended_at, "active": active}


def _detail(ctx: PlatformCtx, tenant: Tenant) -> dict:
    db = ctx.db
    ent = entitlements.load(db, tenant)
    today = date.today()
    owner = next((r for r in _owner_rows(db)), None)
    return {
        "id": tenant.id, "name": tenant.name, "slug": tenant.slug, "status": tenant.status.value,
        "created_at": tenant.created_at, "suspended_at": tenant.suspended_at,
        "suspension_reason": tenant.suspension_reason, "timezone": tenant.timezone, "beta_until": tenant.beta_until,
        "owner": owner, **ent.as_dict(),
        "features_all": [{"code": c, "label": label, "included": c in ent.features} for c, (label, _) in
                         FEATURES.items()],
        "overrides": [_override_out(o, today) for o in db.scalars(
            select(TenantOverride).order_by(TenantOverride.created_at.desc()).limit(50))],
        "notes": [{"id": n.id, "body": n.body, "author_name": n.author_name, "created_at": n.created_at}
                  for n in db.scalars(select(TenantNote).order_by(TenantNote.created_at.desc()).limit(50))],
        "locations": [{"id": loc.id, "name": loc.name, "city": loc.city, "province": loc.province,
                       "is_active": loc.is_active} for loc in db.scalars(select(Location).order_by(Location.name))],
        "audit": _audit_rows(db, tenant_id=tenant.id, limit=50) if ctx.has("audit.view") else None,
        "feedback": [_feedback_out(f) for f in db.scalars(
            select(TenantFeedback).order_by(TenantFeedback.created_at.desc()).limit(50))],
        "billing": billing_detail(db, tenant),
        "invoices": [billing.invoice_out(i) for i in billing.invoices(db, 50)],
        "support_grant": support.grant_out(support.active_grant(db)),  # 8c
        "usage_history": usage.history(db, tenant.id, 30),  # 8c: nightly counts, oldest first
    }


def billing_detail(db: Session, tenant: Tenant) -> dict:
    sub = billing.get_sub(db, tenant.id)
    st = billing.status(tenant, sub)
    amount, desc = billing.plan_amount(db, tenant)
    province = billing.province_of(db, sub)
    return {**st.as_dict(), "stored_state": sub.state if sub else None, "province": province,
            "monthly_cents": amount, "monthly_description": desc, "taxes": billing.taxes(province, amount),
            "stripe_customer_id": sub.stripe_customer_id if sub else None,
            "stripe_subscription_id": sub.stripe_subscription_id if sub else None,
            "stripe_status": sub.stripe_status if sub else None}


def _feedback_out(f) -> dict:  # noqa: ANN001  (a TenantFeedback or a platform_feedback() row)
    return {"id": f.id, "tenant_id": f.tenant_id, "tenant_name": getattr(f, "tenant_name", None),
            "author_name": f.author_name, "page": f.page, "app": f.app, "message": f.message,
            "created_at": f.created_at, "handled_at": f.handled_at, "handled_by_name": f.handled_by_name}


def _owner_rows(db: Session) -> list[dict]:
    from app.models import Employee, Role

    q = (select(Employee).join(Role, Role.id == Employee.role_id)
         .where(Role.is_system.is_(True), Role.name == "Owner", Employee.email.is_not(None))
         .order_by(Employee.created_at))
    return [{"name": f"{e.first_name} {e.last_name}".strip(), "email": e.email, "is_active": e.is_active}
            for e in db.scalars(q)]


@router.get("/tenants/{tenant_id}")
def get_tenant(tenant_id: uuid.UUID, ctx: PlatformCtx = Depends(platform("tenants.view"))):
    tenant = _bind(ctx, tenant_id)
    ctx.audit("platform.tenant_viewed", tenant_id=tenant.id)
    out = _detail(ctx, tenant)
    ctx.db.commit()
    return out


class PlanChangeIn(Schema):
    plan_code: str
    reason: Reason


@router.post("/tenants/{tenant_id}/plan")
def change_plan(tenant_id: uuid.UUID, body: PlanChangeIn, ctx: PlatformCtx = Depends(platform("tenants.plan"))):
    """Move a tenant to another plan. Nothing is removed on a downgrade: a tenant over its new limits keeps what it
    has and cannot add more; areas outside the plan are hidden, and their data stays."""
    plan = ctx.db.get(Plan, body.plan_code)
    if plan is None or not plan.is_active:
        raise AppError("Choose an active plan", code="plan_unavailable")
    tenant = _bind(ctx, tenant_id, lock=True)
    old = tenant.plan_code
    if old == plan.code:
        raise AppError("The tenant is already on this plan", code="no_change")
    tenant.plan_code = plan.code
    ctx.db.flush()
    ctx.audit("platform.plan_changed", tenant_id=tenant.id, reason=body.reason, data={"from": old, "to": plan.code})
    out = _detail(ctx, tenant)
    ctx.db.commit()
    # a downgrade keeps everything: the tenant just cannot add more until under the new limits
    return out | {"over_limits": [x for x in out["limits"] if x["allowed"] is not None and x["used"] > x["allowed"]]}


class OverrideIn(Schema):
    kind: Literal["locations", "devices", "staff", "feature"]
    amount: int | None = Field(default=None, ge=1, le=1000)
    feature: str | None = None
    ends_on: date | None = None
    reason: Reason

    @model_validator(mode="after")
    def _shape(self):  # noqa: ANN202
        if self.kind == "feature":
            if self.feature not in FEATURES:
                raise ValueError(f"feature must be one of: {', '.join(FEATURES)}")
            self.amount = None
        else:
            if self.amount is None:
                raise ValueError("amount is required for a limit override")
            self.feature = None
        if self.ends_on is not None and self.ends_on < date.today():
            raise ValueError("ends_on is in the past")
        return self


@router.post("/tenants/{tenant_id}/overrides", status_code=201)
def add_override(tenant_id: uuid.UUID, body: OverrideIn, ctx: PlatformCtx = Depends(platform("tenants.plan"))):
    tenant = _bind(ctx, tenant_id)
    o = TenantOverride(tenant_id=tenant.id, kind=body.kind, amount=body.amount, feature=body.feature,
                       ends_on=body.ends_on, reason=body.reason, created_by=ctx.user.id)
    ctx.db.add(o)
    ctx.db.flush()
    ctx.audit("platform.override_added", tenant_id=tenant.id, reason=body.reason,
              data={"override_id": str(o.id), "kind": o.kind, "amount": o.amount, "feature": o.feature,
                    "ends_on": o.ends_on.isoformat() if o.ends_on else None})
    out = _detail(ctx, tenant)
    ctx.db.commit()
    return out


class ReasonIn(Schema):
    reason: Reason


@router.post("/tenants/{tenant_id}/overrides/{override_id}/end")
def end_override(tenant_id: uuid.UUID, override_id: uuid.UUID, body: ReasonIn,
                 ctx: PlatformCtx = Depends(platform("tenants.plan"))):
    tenant = _bind(ctx, tenant_id)
    o = ctx.db.get(TenantOverride, override_id)
    if o is None:
        raise NotFound("Override not found")
    if o.ended_at is not None:
        raise AppError("This override has already ended", code="already_ended")
    o.ended_at = datetime.now(UTC)
    ctx.db.flush()  # the session does not autoflush: the limits below must no longer count this override
    ctx.audit("platform.override_ended", tenant_id=tenant.id, reason=body.reason,
              data={"override_id": str(o.id), "kind": o.kind})
    out = _detail(ctx, tenant)
    ctx.db.commit()
    return out


@router.post("/tenants/{tenant_id}/suspend")
def suspend(tenant_id: uuid.UUID, body: ReasonIn, ctx: PlatformCtx = Depends(platform("tenants.status"))):
    """Stops all sign-in, terminals, kitchen screens and online ordering at once. Nothing is deleted."""
    tenant = _bind(ctx, tenant_id, lock=True)
    if tenant.status == TenantStatus.SUSPENDED:
        raise AppError("This tenant is already suspended", code="already_suspended")
    tenant.status_before_suspension = tenant.status.value
    tenant.status, tenant.suspended_at, tenant.suspension_reason = (TenantStatus.SUSPENDED, datetime.now(UTC),
                                                                    body.reason)
    ctx.audit("platform.tenant_suspended", tenant_id=tenant.id, reason=body.reason,
              data={"previous_status": tenant.status_before_suspension})
    out = _detail(ctx, tenant)
    ctx.db.commit()
    return out


@router.post("/tenants/{tenant_id}/reactivate")
def reactivate(tenant_id: uuid.UUID, body: ReasonIn, ctx: PlatformCtx = Depends(platform("tenants.status"))):
    tenant = _bind(ctx, tenant_id, lock=True)
    if tenant.status != TenantStatus.SUSPENDED:
        raise AppError("This tenant is not suspended", code="not_suspended")
    previous = tenant.status_before_suspension or TenantStatus.ACTIVE.value
    tenant.status = TenantStatus(previous if previous != TenantStatus.SUSPENDED.value else "active")
    tenant.suspended_at = tenant.suspension_reason = tenant.status_before_suspension = None
    ctx.audit("platform.tenant_reactivated", tenant_id=tenant.id, reason=body.reason,
              data={"status": tenant.status.value})
    out = _detail(ctx, tenant)
    ctx.db.commit()
    return out


class BetaIn(Schema):
    beta_until: date | None  # empty ends the beta (the tenant then follows the normal plan and billing)
    reason: Reason


@router.post("/tenants/{tenant_id}/beta")
def set_beta(tenant_id: uuid.UUID, body: BetaIn, ctx: PlatformCtx = Depends(platform("tenants.plan"))):
    """Mark a tenant as a beta tester free until a date, move the date, or end the beta."""
    tenant = _bind(ctx, tenant_id, lock=True)
    old = tenant.beta_until
    tenant.beta_until = body.beta_until
    ctx.audit("platform.beta_changed", tenant_id=tenant.id, reason=body.reason,
              data={"from": old.isoformat() if old else None,
                    "to": body.beta_until.isoformat() if body.beta_until else None})
    out = _detail(ctx, tenant)
    ctx.db.commit()
    return out


@router.get("/feedback")
def list_feedback(open: bool = False, limit: int = Query(default=200, ge=1, le=500),
                  ctx: PlatformCtx = Depends(platform("tenants.view"))):
    """Feedback from every restaurant, newest first (``open``: only what nobody has handled yet)."""
    rows = ctx.db.execute(text("SELECT * FROM platform_feedback(:o, :n)"), {"o": open, "n": limit}).all()
    ctx.db.rollback()
    return [_feedback_out(r) for r in rows]


@router.post("/tenants/{tenant_id}/feedback/{feedback_id}/handled")
def feedback_handled(tenant_id: uuid.UUID, feedback_id: uuid.UUID,
                     ctx: PlatformCtx = Depends(platform("tenants.notes"))):
    tenant = _bind(ctx, tenant_id)
    f = ctx.db.get(TenantFeedback, feedback_id)
    if f is None:
        raise NotFound("Feedback not found")
    if f.handled_at is None:
        f.handled_at, f.handled_by_name = datetime.now(UTC), ctx.user.name
        ctx.audit("platform.feedback_handled", tenant_id=tenant.id, data={"feedback_id": str(f.id)})
    out = _feedback_out(f)
    ctx.db.commit()
    return out


class NoteIn(Schema):
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


@router.post("/tenants/{tenant_id}/notes", status_code=201)
def add_note(tenant_id: uuid.UUID, body: NoteIn, ctx: PlatformCtx = Depends(platform("tenants.notes"))):
    tenant = _bind(ctx, tenant_id)
    n = TenantNote(tenant_id=tenant.id, body=body.body, author_id=ctx.user.id, author_name=ctx.user.name)
    ctx.db.add(n)
    ctx.db.flush()
    ctx.audit("platform.note_added", tenant_id=tenant.id, data={"note_id": str(n.id)})
    ctx.db.commit()
    return {"id": n.id, "body": n.body, "author_name": n.author_name, "created_at": n.created_at}


class OnboardIn(Schema):
    """A restaurant set up by platform staff. The owner gets a one-time password to sign in with and change."""

    company_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    restaurant_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    owner_first_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    owner_last_name: Annotated[str, StringConstraints(max_length=100)] = ""
    email: EmailStr
    location_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    province: str
    city: str | None = Field(default=None, max_length=120)
    timezone: str = "America/Toronto"
    plan_code: str
    beta_until: date | None = None  # a beta tester, free until this date
    reason: Reason

    @field_validator("province")
    @classmethod
    def _province(cls, v: str) -> str:
        v = v.upper()
        if v not in PROVINCES:
            raise ValueError("must be a Canadian province or territory code")
        return v


@router.post("/tenants", status_code=201)
def onboard(body: OnboardIn, ctx: PlatformCtx = Depends(platform("tenants.status"))):
    plan = ctx.db.get(Plan, body.plan_code)
    if plan is None or not plan.is_active:
        raise AppError("Choose an active plan", code="plan_unavailable")
    temp = secrets.token_urlsafe(12)
    data = RegisterTenantIn(**body.model_dump(exclude={"plan_code", "reason", "beta_until"}), password=temp)
    try:
        tenant, owner = create_tenant(ctx.db, data, plan_code=plan.code)
        tenant.beta_until = body.beta_until
        from app.core.audit import record as tenant_record

        tenant_record(ctx.db, "tenant.onboarded_by_platform", entity_type="tenant", entity_id=tenant.id,
                      data={"platform_user": ctx.user.name})
        ctx.audit("platform.tenant_onboarded", tenant_id=tenant.id, reason=body.reason,
                  data={"plan": plan.code, "owner_email": owner.email})
        ctx.db.commit()
    except IntegrityError:
        ctx.db.rollback()
        raise Conflict("An account with this email already exists", code="email_taken") from None
    return {"id": tenant.id, "name": tenant.name, "owner_email": owner.email, "temporary_password": temp}


# ======================= plans =======================
class PlanFields(Schema):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    description: str | None = Field(default=None, max_length=300)
    price_cents: int = Field(ge=0, le=10_000_000)
    extra_location_price_cents: int = Field(default=0, ge=0, le=10_000_000)
    included_locations: int | None = Field(default=None, ge=1)
    max_locations: int | None = Field(default=None, ge=1)
    max_devices: int | None = Field(default=None, ge=1)
    devices_per_location: int | None = Field(default=None, ge=1)
    max_staff: int | None = Field(default=None, ge=1)
    features: list[str] = []
    sort_order: int = 0
    is_active: bool = True

    @field_validator("features")
    @classmethod
    def _features(cls, v: list[str]) -> list[str]:
        unknown = set(v) - set(FEATURES)
        if unknown:
            raise ValueError(f"unknown features: {', '.join(sorted(unknown))}")
        return [f for f in FEATURES if f in v]


class PlanIn(PlanFields):
    code: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,39}$")]


def _plan_out(p: Plan, tenants: int) -> dict:
    return {k: getattr(p, k) for k in ("code", "name", "description", "price_cents", "extra_location_price_cents",
                                       "included_locations", "max_locations", "max_devices", "devices_per_location",
                                       "max_staff", "features", "sort_order", "is_active", "stripe_price_id")} | {"tenants": tenants}


@router.get("/plans")
def list_plans(ctx: PlatformCtx = Depends(platform("tenants.view"))):
    counts: dict[str, int] = {}
    for r in _overview(ctx.db):
        counts[r.plan_code] = counts.get(r.plan_code, 0) + 1
    plans = ctx.db.scalars(select(Plan).order_by(Plan.sort_order, Plan.code)).all()
    return {"plans": [_plan_out(p, counts.get(p.code, 0)) for p in plans],
            "features": [{"code": c, "label": label} for c, (label, _) in FEATURES.items()]}


@router.post("/plans", status_code=201)
def create_plan(body: PlanIn, ctx: PlatformCtx = Depends(platform("plans.manage"))):
    if ctx.db.get(Plan, body.code) is not None:
        raise Conflict("A plan with this code exists", code="duplicate")
    p = Plan(**body.model_dump())
    ctx.db.add(p)
    ctx.audit("platform.plan_created", data=body.model_dump())
    ctx.db.commit()
    return _plan_out(p, 0)


@router.put("/plans/{code}")
def update_plan(code: str, body: PlanFields, ctx: PlatformCtx = Depends(platform("plans.manage"))):
    """Edit a plan. Changes apply to its tenants at once. Retiring (is_active false) keeps existing tenants on it
    but stops new ones; plans are never deleted."""
    p = ctx.db.get(Plan, code, with_for_update=True)
    if p is None:
        raise NotFound("Plan not found")
    before = _plan_out(p, 0)
    for k, v in body.model_dump().items():
        setattr(p, k, v)
    after = _plan_out(p, 0)
    changes = {k: [before[k], after[k]] for k in after if before[k] != after[k]}
    if changes:
        ctx.audit("platform.plan_updated", data={"code": code, "changes": changes})
    ctx.db.commit()
    return after


# ======================= audit =======================
def _audit_rows(db: Session, *, tenant_id: uuid.UUID | None = None, action: str | None = None,
                before: datetime | None = None, limit: int = 100) -> list[dict]:
    q = select(PlatformAuditLog).order_by(PlatformAuditLog.created_at.desc()).limit(limit)
    if tenant_id:
        q = q.where(PlatformAuditLog.tenant_id == tenant_id)
    if action:
        q = q.where(PlatformAuditLog.action == action)
    if before:
        q = q.where(PlatformAuditLog.created_at < before)
    return [{"id": a.id, "created_at": a.created_at, "actor_name": a.actor_name, "action": a.action,
             "tenant_id": a.tenant_id, "reason": a.reason, "data": a.data,
             "ip_address": str(a.ip_address) if a.ip_address else None} for a in db.scalars(q)]


@router.get("/audit")
def audit_log(tenant_id: uuid.UUID | None = None, action: str | None = Query(default=None, max_length=80),
              before: datetime | None = None, limit: int = Query(default=100, ge=1, le=500),
              ctx: PlatformCtx = Depends(platform("audit.view"))):
    rows = _audit_rows(ctx.db, tenant_id=tenant_id, action=action, before=before, limit=limit)
    names = {r.id: r.name for r in _overview(ctx.db)}
    return [r | {"tenant_name": names.get(r["tenant_id"])} for r in rows]


# ======================= platform staff =======================
class StaffIn(Schema):
    email: EmailStr
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    role: Literal["owner", "support", "billing"]
    password: Password


class StaffPatch(Schema):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    role: Literal["owner", "support", "billing"] | None = None
    is_active: bool | None = None


def _staff_out(u: PlatformUser) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "is_active": u.is_active,
            "two_step": u.totp_confirmed_at is not None, "recovery_codes_left": len(u.recovery_codes or []),
            "last_login_at": u.last_login_at, "created_at": u.created_at}


@router.get("/staff")
def list_staff(ctx: PlatformCtx = Depends(platform("staff.manage"))):
    return [_staff_out(u) for u in ctx.db.scalars(select(PlatformUser).order_by(PlatformUser.name))]


@router.post("/staff", status_code=201)
def create_staff(body: StaffIn, ctx: PlatformCtx = Depends(platform("staff.manage"))):
    """The new user signs in with this password and sets up their authenticator app on first sign-in."""
    if ctx.db.scalar(select(PlatformUser).where(func.lower(PlatformUser.email) == body.email.lower())):
        raise Conflict("A platform user with this email exists", code="email_taken")
    u = PlatformUser(email=body.email.lower(), name=body.name, role=body.role,
                     password_hash=hash_password(body.password), recovery_codes=[])
    ctx.db.add(u)
    ctx.db.flush()
    ctx.audit("platform.staff_created", data={"user_id": str(u.id), "email": u.email, "role": u.role})
    ctx.db.commit()
    return _staff_out(u)


def _active_owners(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(PlatformUser).where(
        PlatformUser.role == "owner", PlatformUser.is_active.is_(True))) or 0


@router.patch("/staff/{user_id}")
def patch_staff(user_id: uuid.UUID, body: StaffPatch, ctx: PlatformCtx = Depends(platform("staff.manage"))):
    u = ctx.db.get(PlatformUser, user_id, with_for_update=True)
    if u is None:
        raise NotFound("Platform user not found")
    data = body.model_dump(exclude_unset=True, exclude_none=True)
    losing_owner = u.role == "owner" and u.is_active and (data.get("is_active") is False
                                                          or data.get("role", "owner") != "owner")
    if losing_owner and u.id == ctx.user.id:
        raise AppError("You cannot deactivate yourself or change your own role", code="self_change")
    if losing_owner and _active_owners(ctx.db) <= 1:
        raise AppError("At least one active platform owner is required", code="last_owner")
    changes = {k: [getattr(u, k), v] for k, v in data.items() if getattr(u, k) != v}
    for k, v in data.items():
        setattr(u, k, v)
    if "is_active" in changes or "role" in changes:
        u.session_epoch += 1  # takes effect at once
    if changes:
        ctx.audit("platform.staff_updated", data={"user_id": str(u.id), "changes": changes})
    ctx.db.commit()
    return _staff_out(u)


@router.post("/staff/{user_id}/reset-two-step")
def reset_two_step(user_id: uuid.UUID, body: ReasonIn, ctx: PlatformCtx = Depends(platform("staff.manage"))):
    """For a lost phone: the user sets up a new authenticator app at their next sign-in."""
    u = ctx.db.get(PlatformUser, user_id, with_for_update=True)
    if u is None:
        raise NotFound("Platform user not found")
    u.totp_secret_enc = u.totp_confirmed_at = u.totp_last_step = None
    u.recovery_codes = []
    u.session_epoch += 1
    ctx.audit("platform.staff_two_step_reset", reason=body.reason, data={"user_id": str(u.id)})
    ctx.db.commit()
    return _staff_out(u)

