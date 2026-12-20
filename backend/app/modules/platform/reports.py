"""Platform reports (Phase 8c): tenants by status and plan, sign-ups, trial-to-paid conversion, monthly recurring
revenue, cancellations and the largest tenants by order volume. Each one exports to CSV.

Revenue comes from Tablyx's own paid invoices (subtotals before tax), so it is complete only once billing is live."""
import csv
import io
from collections import Counter
from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import Plan, PlatformAuditLog, TenantUsageDaily
from app.modules.platform.auth import PlatformCtx, platform

router = APIRouter(prefix="/platform/reports", tags=["platform"])
REPORTS = ("status", "plans", "signups", "trials", "mrr", "cancellations", "largest")
Report = Literal["status", "plans", "signups", "trials", "mrr", "cancellations", "largest"]


def _months(n: int, today: date) -> list[date]:
    out, y, m = [], today.year, today.month
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def _month(d: datetime | date | None) -> date | None:
    return date(d.year, d.month, 1) if d else None


def _converted(r) -> bool:  # noqa: ANN001  (an overview row)
    return r.billing_state in ("active", "past_due") and (r.paid_through is not None or bool(r.stripe_subscription))


def build(db: Session, months: int) -> dict:
    today = datetime.now(UTC).date()
    rows = db.execute(text("SELECT * FROM platform_tenant_overview()")).all()
    mrr = [dict(r._mapping) for r in db.execute(text("SELECT * FROM platform_revenue_months(:n)"), {"n": months})]
    db.rollback()
    plans = {p.code: p for p in db.scalars(select(Plan).order_by(Plan.sort_order))}
    span = _months(months, today)
    first = span[0]

    by_status = Counter(r.status for r in rows)
    live = [r for r in rows if r.status not in ("suspended", "cancelled")]
    by_plan = [{"plan_code": c, "plan_name": p.name, "tenants": sum(1 for r in rows if r.plan_code == c),
                "live": sum(1 for r in live if r.plan_code == c), "paying": sum(1 for r in live if r.plan_code == c
                                                                                and _converted(r))}
               for c, p in plans.items()]

    signups = {m: {"month": m, "signups": 0, "beta": 0} for m in span}
    for r in rows:
        m = _month(r.created_at)
        if m in signups:
            signups[m]["signups"] += 1
            signups[m]["beta"] += 1 if r.beta_until else 0

    # trials: tenants that started on a trial (beta testers and accounts that predate trials are left out)
    cohort = [r for r in rows if r.trial_ends_at is not None and r.beta_until is None]
    trials_by_month = {m: {"month": m, "started": 0, "converted": 0, "trialing": 0, "lapsed": 0} for m in span}
    totals = Counter()
    for r in cohort:
        kind = "converted" if _converted(r) else "trialing" if r.billing_state == "trialing" else "lapsed"
        totals[kind] += 1
        m = _month(r.created_at)
        if m in trials_by_month:
            trials_by_month[m]["started"] += 1
            trials_by_month[m][kind] += 1
    decided = totals["converted"] + totals["lapsed"]
    trials = {"started": len(cohort), "converted": totals["converted"], "trialing": totals["trialing"],
              "lapsed": totals["lapsed"], "rate": round(totals["converted"] / decided, 4) if decided else None,
              "by_month": list(trials_by_month.values())}

    ended = Counter()
    for action, created in db.execute(select(PlatformAuditLog.action, PlatformAuditLog.created_at).where(
            PlatformAuditLog.action.in_(("billing.subscription_ended", "platform.tenant_suspended")),
            PlatformAuditLog.created_at >= datetime(first.year, first.month, 1, tzinfo=UTC))):
        ended[(action, _month(created))] += 1
    cancellations = [{"month": m, "subscriptions_ended": ended[("billing.subscription_ended", m)],
                      "suspended": ended[("platform.tenant_suspended", m)]} for m in span]

    latest = db.scalar(select(func.max(TenantUsageDaily.day)))
    sales = {u.tenant_id: u.sales_30d_cents for u in db.scalars(
        select(TenantUsageDaily).where(TenantUsageDaily.day == latest))} if latest else {}
    largest = [{"tenant_id": r.id, "name": r.name, "plan_code": r.plan_code, "status": r.status,
                "orders_30d": r.orders_30d, "sales_30d_cents": sales.get(r.id), "locations": r.locations,
                "last_order_at": r.last_order_at}
               for r in sorted(rows, key=lambda r: (-r.orders_30d, r.name.lower()))[:20]]

    return {
        "generated_at": datetime.now(UTC), "months": months, "tenants": len(rows),
        "by_status": [{"status": s, "tenants": n} for s, n in sorted(by_status.items())],
        "by_plan": by_plan,
        "signups": list(signups.values()),
        "trials": trials,
        "mrr": mrr, "mrr_current_cents": mrr[-1]["mrr_cents"] if mrr else 0,
        "revenue_note": "From Tablyx's own paid invoices (before tax); complete only once billing is live.",
        "cancellations": cancellations,
        "cancelled_now": by_status.get("cancelled", 0),
        "largest": largest, "usage_day": latest,
    }


def _money(cents: int | None) -> str:
    return "" if cents is None else f"{cents / 100:.2f}"


def table(data: dict, report: str) -> tuple[list[str], list[list]]:
    if report == "status":
        return ["Status", "Tenants"], [[r["status"], r["tenants"]] for r in data["by_status"]]
    if report == "plans":
        return (["Plan code", "Plan", "Tenants", "Live", "Paying"],
                [[r["plan_code"], r["plan_name"], r["tenants"], r["live"], r["paying"]] for r in data["by_plan"]])
    if report == "signups":
        return (["Month", "Sign-ups", "Beta testers"],
                [[r["month"].isoformat(), r["signups"], r["beta"]] for r in data["signups"]])
    if report == "trials":
        return (["Month started", "Trials started", "Converted to paid", "Still on trial", "Lapsed"],
                [[r["month"].isoformat(), r["started"], r["converted"], r["trialing"], r["lapsed"]]
                 for r in data["trials"]["by_month"]])
    if report == "mrr":
        return (["Month", "MRR (CAD, before tax)", "Paying tenants"],
                [[r["month"].isoformat(), _money(r["mrr_cents"]), r["paying_tenants"]] for r in data["mrr"]])
    if report == "cancellations":
        return (["Month", "Subscriptions ended", "Suspended"],
                [[r["month"].isoformat(), r["subscriptions_ended"], r["suspended"]] for r in data["cancellations"]])
    return (["Tenant", "Plan", "Status", "Orders (30 days)", "Sales (30 days, CAD)", "Locations", "Last order"],
            [[r["name"], r["plan_code"], r["status"], r["orders_30d"], _money(r["sales_30d_cents"]), r["locations"],
              r["last_order_at"].isoformat() if r["last_order_at"] else ""] for r in data["largest"]])


def to_csv(header: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for row in rows:  # cells starting with = + - @ would run as formulas in a spreadsheet
        w.writerow([("'" + c) if isinstance(c, str) and c[:1] in ("=", "+", "-", "@") else c for c in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


@router.get("/summary")
def summary(months: int = Query(default=12, ge=1, le=36), ctx: PlatformCtx = Depends(platform("reports.view"))):
    return build(ctx.db, months)


@router.get("/{report}.csv")
def export(report: Report, months: int = Query(default=12, ge=1, le=36),
           ctx: PlatformCtx = Depends(platform("reports.view"))):
    header, rows = table(build(ctx.db, months), report)
    ctx.audit("platform.report_exported", data={"report": report, "months": months})
    ctx.db.commit()
    name = f"tablyx-{report}-{datetime.now(UTC).date().isoformat()}.csv"
    return Response(to_csv(header, rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
