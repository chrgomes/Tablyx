"""Trials and billing (Phase 8b): a tenant's billing state, read-only accounts, Tablyx's own invoices and their
GST/HST, and the reminder and notice emails.

States:
* ``trialing``: a new sign-up, 14 days on its plan (Growth by default).
* ``active``: paid (Stripe Billing, or marked paid by Tablyx staff for an e-transfer or cheque). Existing tenants
  from before 8b are active with no end date.
* ``past_due``: a payment failed (or a hand-paid period ran out): everything still works for 7 days of grace.
* ``read_only``: the trial or the grace ended, or the subscription was cancelled. No new orders on any channel; open
  orders can still be finished and paid; sign-in, reports, exports and choosing a plan still work. Nothing is deleted.
* ``beta`` (worked out, never stored): a beta tester before its "free until" date. Full access, no charge. When the
  beta ends, the tenant follows its trial (which runs at least to the end of the beta) and then billing.

The stored ``state`` is what was last recorded. The effective state is worked out from the dates on every request
(``status``), so access never waits for the background job; the job (``run_due``) records the change, writes the
platform audit log and sends the emails.
"""
import logging
import math
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.errors import Forbidden
from app.models import Employee, Location, Plan, Role, SubscriptionInvoice, Tenant, TenantSubscription
from app.models.enums import TenantStatus

log = logging.getLogger(__name__)

TRIAL_DAYS = 14
GRACE_DAYS = 7  # after a failed payment, before the account becomes read-only (to confirm; see the 8b checklist)
REMINDER_DAYS = (4, 1)  # trial reminders: 4 days and 1 day left (days 10 and 13 of a 14-day trial)

# GST/HST on Tablyx's own invoices, by the restaurant's province (place of supply), in basis points. PST and QST are
# not charged. TO CONFIRM WITH THE ACCOUNTANT before invoicing for real (or switch to Stripe Tax).
GST_HST_BPS: dict[str, tuple[str, int]] = {
    "AB": ("GST", 500), "BC": ("GST", 500), "MB": ("GST", 500), "SK": ("GST", 500), "QC": ("GST", 500),
    "NT": ("GST", 500), "NU": ("GST", 500), "YT": ("GST", 500),
    "ON": ("HST", 1300), "NB": ("HST", 1500), "NL": ("HST", 1500), "NS": ("HST", 1400), "PE": ("HST", 1500),
}

REASON_TEXT = {
    "trial_ended": "Your free trial has ended. Choose a plan to take orders again.",
    "payment_failed": "A payment did not go through and the 7-day grace period has ended. Update your payment "
                      "details to take orders again.",
    "subscription_ended": "Your Tablyx subscription has ended. Choose a plan to take orders again.",
    "period_ended": "Your paid period has ended. Pay your Tablyx invoice to take orders again.",
}


def now() -> datetime:
    return datetime.now(UTC)


# ======================= state =======================
@dataclass
class Status:
    state: str  # beta | trialing | active | past_due | read_only
    reason: str | None = None  # why read-only (or past due): trial_ended | payment_failed | subscription_ended | ...
    trial_ends_at: datetime | None = None
    grace_ends_at: datetime | None = None
    paid_through: date | None = None
    current_period_end: datetime | None = None
    days_left: int | None = None  # trial or beta days left, grace days left when past due
    beta_until: date | None = None
    stripe: bool = False  # paying through Stripe Billing
    cancel_at_period_end: bool = False

    @property
    def read_only(self) -> bool:
        return self.state == "read_only"

    @property
    def message(self) -> str | None:
        if self.state == "read_only":
            return REASON_TEXT.get(self.reason or "", "This account is read-only.")
        return None

    def as_dict(self) -> dict:
        return {**asdict(self), "read_only": self.read_only, "message": self.message}


def get_sub(db: Session, tenant_id: uuid.UUID, *, lock: bool = False) -> TenantSubscription | None:
    """The tenant's subscription row (the session must be bound to the tenant)."""
    q = select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return db.scalar(q)


def start_trial(db: Session, tenant: Tenant, *, at: datetime | None = None) -> TenantSubscription:
    """A new tenant's subscription: a 14-day trial."""
    at = at or now()
    sub = TenantSubscription(tenant_id=tenant.id, state="trialing", state_changed_at=at,
                             trial_ends_at=at + timedelta(days=TRIAL_DAYS), reminders_sent=[])
    db.add(sub)
    return sub


def ensure_sub(db: Session, tenant: Tenant) -> TenantSubscription:
    """The row, made if missing (tenants created before 8b have one from the migration; this covers any other)."""
    sub = get_sub(db, tenant.id, lock=True)
    if sub is None:
        sub = TenantSubscription(tenant_id=tenant.id, state="active", state_changed_at=now(), reminders_sent=[])
        db.add(sub)
        db.flush()
    return sub


def _day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=UTC)


def trial_end(tenant: Tenant, sub: TenantSubscription) -> datetime | None:
    """The trial runs at least until the end of a beta (the day after ``beta_until``)."""
    end = sub.trial_ends_at
    if tenant.beta_until:
        after_beta = _day_start(tenant.beta_until + timedelta(days=1))
        end = after_beta if end is None or end < after_beta else end
    return end


def _days_until(when: datetime, at: datetime) -> int:
    return max(0, math.ceil((when - at).total_seconds() / 86400))


def status(tenant: Tenant, sub: TenantSubscription | None, at: datetime | None = None) -> Status:
    """The effective billing state now (pure: nothing is written)."""
    at = at or now()
    if sub is None:  # no subscription row: never blocked
        return Status(state="active", beta_until=tenant.beta_until)
    base = dict(trial_ends_at=trial_end(tenant, sub), grace_ends_at=sub.grace_ends_at, paid_through=sub.paid_through,
                current_period_end=sub.current_period_end, beta_until=tenant.beta_until,
                stripe=sub.stripe_subscription_id is not None, cancel_at_period_end=sub.cancel_at_period_end)
    today = at.date()
    if tenant.beta_until and today <= tenant.beta_until:
        return Status(state="beta", days_left=(tenant.beta_until - today).days + 1, **base)
    state, reason = sub.state, sub.read_only_reason
    if state == "trialing":
        end = base["trial_ends_at"]
        if end is not None and at >= end:
            return Status(state="read_only", reason="trial_ended", **base)
        return Status(state="trialing", days_left=_days_until(end, at) if end else None, **base)
    if state == "past_due":
        if sub.grace_ends_at is not None and at >= sub.grace_ends_at:
            return Status(state="read_only", reason=reason or "payment_failed", **base)
        return Status(state="past_due", reason=reason or "payment_failed",
                      days_left=_days_until(sub.grace_ends_at, at) if sub.grace_ends_at else None, **base)
    if state == "active" and sub.paid_through and not sub.stripe_subscription_id and today > sub.paid_through:
        grace_end = _day_start(sub.paid_through + timedelta(days=1 + GRACE_DAYS))
        base["grace_ends_at"] = grace_end
        if at >= grace_end:
            return Status(state="read_only", reason="period_ended", **base)
        return Status(state="past_due", reason="period_ended", days_left=_days_until(grace_end, at), **base)
    if state == "read_only":
        return Status(state="read_only", reason=reason, **base)
    return Status(state="active", **base)


def status_for(db: Session, tenant: Tenant) -> Status:
    return status(tenant, get_sub(db, tenant.id))


def ensure_can_take_orders(db: Session, tenant_id: uuid.UUID) -> None:
    """Refuse a NEW order (any channel) while the account is read-only. Open orders are not affected."""
    tenant = db.get(Tenant, tenant_id)
    st = status_for(db, tenant)
    if st.read_only:
        raise Forbidden(st.message or "This account is read-only", code="account_read_only",
                        details={"reason": st.reason})


def is_read_only(db: Session, tenant_id: uuid.UUID) -> bool:
    return status_for(db, db.get(Tenant, tenant_id)).read_only


# ======================= transitions =======================
def _set(sub: TenantSubscription, state: str, reason: str | None = None) -> None:
    if sub.state != state or sub.read_only_reason != reason:
        sub.state, sub.read_only_reason, sub.state_changed_at = state, reason, now()


def activate(tenant: Tenant, sub: TenantSubscription) -> None:
    """Paid: full access. A trial tenant becomes active."""
    _set(sub, "active")
    sub.grace_ends_at = None
    if tenant.status == TenantStatus.TRIAL:
        tenant.status = TenantStatus.ACTIVE
    elif tenant.status == TenantStatus.SUSPENDED and tenant.status_before_suspension == TenantStatus.TRIAL.value:
        tenant.status_before_suspension = TenantStatus.ACTIVE.value


def payment_failed(sub: TenantSubscription, at: datetime | None = None) -> None:
    """Past due, with 7 days of grace (counted from the first failure, not reset by retries)."""
    at = at or now()
    if sub.state != "past_due":
        _set(sub, "past_due", "payment_failed")
        sub.grace_ends_at = at + timedelta(days=GRACE_DAYS)


def make_read_only(sub: TenantSubscription, reason: str) -> None:
    _set(sub, "read_only", reason)


# ======================= invoices and tax =======================
def province_of(db: Session, sub: TenantSubscription | None) -> str | None:
    if sub is not None and sub.billing_province:
        return sub.billing_province
    return db.scalar(select(Location.province).where(Location.is_active.is_(True)).order_by(Location.created_at)
                     .limit(1))


def taxes(province: str | None, subtotal_cents: int) -> list[dict]:
    """GST or HST on a subtotal (half-up to the cent). Unknown province: none (to be reviewed)."""
    if not province or province not in GST_HST_BPS:
        return []
    name, bps = GST_HST_BPS[province]
    return [{"name": name, "rate_bps": bps, "amount_cents": (subtotal_cents * bps + 5000) // 10000}]


def plan_amount(db: Session, tenant: Tenant) -> tuple[int, str]:
    """Monthly price of the tenant's plan, with extra locations over the included ones (before tax)."""
    plan = db.get(Plan, tenant.plan_code)
    locations = db.scalar(select(func.count()).select_from(Location).where(Location.is_active.is_(True))) or 0
    extra = max(0, locations - plan.included_locations) if plan.included_locations is not None else 0
    amount = plan.price_cents + extra * plan.extra_location_price_cents
    desc = f"Tablyx {plan.name} plan" + (f" + {extra} extra location{'s' if extra != 1 else ''}" if extra else "")
    return amount, desc


def next_number(db: Session) -> str:
    n = db.execute(text("SELECT nextval('subscription_invoice_number_seq')")).scalar()
    return f"TBX-{n:06d}"


def create_invoice(db: Session, tenant: Tenant, sub: TenantSubscription, *, period_start: date, period_end: date,
                   subtotal_cents: int, description: str, due_on: date | None = None,
                   created_by_name: str | None = None) -> SubscriptionInvoice:
    province = province_of(db, sub)
    lines = taxes(province, subtotal_cents)
    tax = sum(t["amount_cents"] for t in lines)
    inv = SubscriptionInvoice(
        tenant_id=tenant.id, number=next_number(db), status="open", period_start=period_start, period_end=period_end,
        plan_code=tenant.plan_code, description=description[:300], subtotal_cents=subtotal_cents, tax_lines=lines,
        tax_cents=tax, total_cents=subtotal_cents + tax, currency=tenant.currency or "CAD", province=province,
        due_on=due_on or period_start, created_by_name=created_by_name)
    db.add(inv)
    db.flush()
    return inv


def mark_paid(tenant: Tenant, sub: TenantSubscription, inv: SubscriptionInvoice, *, method: str, reference: str | None,
              paid_at: datetime | None = None) -> None:
    """Paid by hand (e-transfer, cheque): the invoice is paid and the tenant active through the invoice's period."""
    inv.status, inv.paid_at, inv.paid_via = "paid", paid_at or now(), "manual"
    inv.payment_method, inv.reference = method, reference
    if not sub.stripe_subscription_id:
        sub.paid_through = max(sub.paid_through or inv.period_end, inv.period_end)
    activate(tenant, sub)


def invoice_out(i: SubscriptionInvoice) -> dict:
    return {"id": i.id, "number": i.number, "status": i.status, "period_start": i.period_start,
            "period_end": i.period_end, "plan_code": i.plan_code, "description": i.description,
            "subtotal_cents": i.subtotal_cents, "tax_lines": i.tax_lines, "tax_cents": i.tax_cents,
            "total_cents": i.total_cents, "currency": i.currency, "province": i.province, "due_on": i.due_on,
            "paid_at": i.paid_at, "paid_via": i.paid_via, "payment_method": i.payment_method,
            "reference": i.reference, "void_reason": i.void_reason, "hosted_url": i.hosted_url, "pdf_url": i.pdf_url,
            "created_at": i.created_at, "created_by_name": i.created_by_name}


def invoices(db: Session, limit: int = 100) -> list[SubscriptionInvoice]:
    return list(db.scalars(select(SubscriptionInvoice).order_by(SubscriptionInvoice.created_at.desc()).limit(limit)))


# ======================= emails and the background job =======================
def _owner(db: Session) -> Employee | None:
    return db.scalar(select(Employee).join(Role, Role.id == Employee.role_id)
                     .where(Role.is_system.is_(True), Role.name == "Owner", Employee.is_active.is_(True),
                            Employee.email.is_not(None)).order_by(Employee.created_at).limit(1))


def _email(db: Session, kind: str, subject: str, body: str) -> bool:
    """Queue an email to the owner in the outbox (recorded as skipped when the server has no email set up)."""
    from app.modules.analytics.alerts import queue_email

    owner = _owner(db)
    loc = db.scalar(select(Location.id).order_by(Location.created_at).limit(1))
    if owner is None or loc is None:
        return False
    queue_email(db, loc, owner.email, subject, f"Hello {owner.first_name},\n\n{body}\n\nThe Tablyx team",
                kind=f"billing_{kind}")
    return True


def _app_url(path: str) -> str:
    from app.core.config import get_settings

    return (get_settings().public_app_url or "").rstrip("/") + path


def run_due(db: Session, tenant: Tenant, at: datetime | None = None) -> list[str]:
    """Record a change of effective state, and send due reminders and notices. Returns what was done.
    The session is bound to the tenant; the caller commits."""
    from app.modules.platform.auth import record

    at = at or now()
    sub = get_sub(db, tenant.id, lock=True)
    if sub is None:
        return []
    done: list[str] = []
    st = status(tenant, sub, at)
    sent = list(sub.reminders_sent or [])
    if st.state in ("trialing", "beta") and st.trial_ends_at and sub.state == "trialing":
        left = _days_until(st.trial_ends_at, at)
        key = f"trial-{st.trial_ends_at.date().isoformat()}-{left}"
        if left in REMINDER_DAYS and key not in sent:
            what = "beta" if st.state == "beta" else "free trial"
            if _email(db, "trial_reminder", f"Your Tablyx {what} ends in {left} day{'s' if left != 1 else ''}",
                      f"Your Tablyx {what} ends on {st.trial_ends_at.date():%B %-d, %Y}. Choose a plan before then "
                      f"to keep taking orders: {_app_url('/admin/billing')}\n\nAfter that date the account becomes "
                      "read-only: you can still sign in, see your reports and export your data, but new orders "
                      "stop until a plan is paid. Nothing is deleted."):
                sent.append(key)
                done.append(key)
    if st.state == "read_only" and sub.state != "read_only":
        make_read_only(sub, st.reason or "trial_ended")
        record(db, "billing.read_only", tenant_id=tenant.id, actor_name="billing", reason=st.reason)
        key = f"read_only-{at.date().isoformat()}"
        if _email(db, "read_only", "Your Tablyx account is read-only",
                  f"{st.message}\n\n{_app_url('/admin/billing')}\n\nNothing has been deleted: sign-in, reports and "
                  "exports still work."):
            sent.append(key)
        done.append("read_only")
    elif st.state == "past_due" and sub.state == "active":  # a hand-paid period ran out
        _set(sub, "past_due", st.reason)
        sub.grace_ends_at = st.grace_ends_at
        record(db, "billing.past_due", tenant_id=tenant.id, actor_name="billing", reason=st.reason)
        _email(db, "past_due", "Your Tablyx invoice is due",
               f"Your paid period ended on {sub.paid_through:%B %-d, %Y}. Please pay your Tablyx invoice within "
               f"{GRACE_DAYS} days to keep taking orders: {_app_url('/admin/billing')}")
        done.append("past_due")
    if sent != list(sub.reminders_sent or []):
        sub.reminders_sent = sent
    return done


def run_all(at: datetime | None = None) -> dict[str, int]:
    """One pass over every billed tenant (the worker calls this about once a minute)."""
    from app.core.db import SessionLocal, set_tenant

    totals = {"tenants": 0, "changes": 0}
    with SessionLocal() as db:
        ids = [r[0] for r in db.execute(text("SELECT * FROM billing_tenants()"))]
        db.rollback()
    for tid in ids:
        totals["tenants"] += 1
        with SessionLocal() as db:
            set_tenant(db, tid)
            try:
                totals["changes"] += len(run_due(db, db.get(Tenant, tid), at))
                db.commit()
            except Exception:  # noqa: BLE001 - one tenant's failure must not stop the others
                db.rollback()
                log.exception("billing job failed for tenant %s", tid)
    return totals
