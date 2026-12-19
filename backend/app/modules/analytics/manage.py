"""Analytics settings API (Phase 7c): KPI targets (audited, with history), the business's KPI labels, visibility
and order, each user's dashboard preferences, saved report views and their email schedules, saved comparison
periods, monthly marketing spend, alert rules, the alerts they fired, and stored day-close KPI values.

Changing targets, alert rules, KPI labels and marketing spend needs analytics.manage. Anyone with analytics.view
manages their own preferences, saved views, comparison periods and schedules sent to themselves; sending a
schedule to other people needs analytics.manage."""
import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.core.audit import audit
from app.core.config import get_settings
from app.core.deps import Ctx, require, utcnow
from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.core.permissions import P
from app.models import (
    AlertEvent,
    AlertRule,
    AuditLog,
    DashboardPreference,
    Employee,
    KpiMeasurement,
    KpiSetting,
    KpiTarget,
    Location,
    MarketingSpend,
    ReportSchedule,
    SavedComparisonPeriod,
    SavedReport,
)
from app.models.enums import (
    AlertCondition,
    AlertScope,
    AlertSeverity,
    ScheduleFrequency,
)
from app.modules.analytics import kpis, scheduled
from app.modules.analytics.business_day import COMPARISONS, PRESETS
from app.modules.platform.entitlements import require_feature
from app.modules.staff.service import emp_name

ADVANCED = Depends(require_feature("advanced_analytics"))  # alerts, schedules, insights, forecasts
router = APIRouter(prefix="/analytics", tags=["analytics settings"])
view = require(P.ANALYTICS_VIEW)
manage = require(P.ANALYTICS_VIEW, P.ANALYTICS_MANAGE)
ReportName = Literal["dashboard", "sales", "financial", "kitchen", "menu", "inventory", "front_of_house", "labour",
                     "locations", "daily_summary"]


def _kpi(ctx: Ctx, key: str) -> kpis.Kpi:
    k = kpis.KPIS.get(key)
    if k is None:
        raise AppError(f"Unknown KPI {key!r}", code="unknown_kpi")
    if not kpis.allowed(k, ctx.principal.permissions):
        raise Forbidden(f"Missing permission: {k.permission}", code="permission_denied")
    return k


def _location(ctx: Ctx, location_id: uuid.UUID | None) -> None:
    """A setting for one location needs access to it; one for every location needs access to all of them."""
    if location_id is None:
        if not ctx.principal.all_locations:
            raise Forbidden("Only someone with access to every location can set this for all locations",
                            code="location_denied")
        return
    ctx.principal.require_location(location_id)
    if ctx.db.get(Location, location_id) is None:
        raise NotFound("Location not found")


def _visible(ctx: Ctx, location_id: uuid.UUID | None) -> bool:
    return location_id is None or ctx.principal.can_access_location(location_id)


def _names(ctx: Ctx, ids) -> dict:  # noqa: ANN001
    ids = {i for i in ids if i}
    return {e.id: emp_name(e) for e in ctx.db.scalars(select(Employee).where(Employee.id.in_(ids)))} if ids else {}


def _num(v: Decimal | float | None) -> float | None:
    return float(v) if v is not None else None


# ---------- targets ----------
class TargetIn(BaseModel):
    kpi_key: str
    location_id: uuid.UUID | None = None
    value: Decimal = Field(ge=-10**11, le=10**11)


def _target_out(t: KpiTarget, names: dict) -> dict:
    k = kpis.KPIS.get(t.kpi_key)
    return {"id": t.id, "kpi_key": t.kpi_key, "location_id": t.location_id, "value": _num(t.value),
            "unit": k.unit if k else None, "per_day": t.kpi_key in kpis.ADDITIVE, "updated_at": t.updated_at,
            "updated_by": names.get(t.updated_by_employee_id)}


@router.get("/targets")
def list_targets(ctx: Ctx = Depends(view)):
    rows = [t for t in ctx.db.scalars(select(KpiTarget).order_by(KpiTarget.kpi_key))
            if t.kpi_key in kpis.KPIS and kpis.allowed(kpis.KPIS[t.kpi_key], ctx.principal.permissions)
            and _visible(ctx, t.location_id)]
    names = _names(ctx, [t.updated_by_employee_id for t in rows])
    return [_target_out(t, names) for t in rows]


@router.put("/targets")
def set_target(body: TargetIn, ctx: Ctx = Depends(manage)):
    """Set (or change) a KPI target. Amounts and counts are per open business day. Every change is audited."""
    _kpi(ctx, body.kpi_key)
    _location(ctx, body.location_id)
    t = ctx.db.scalar(select(KpiTarget).where(KpiTarget.kpi_key == body.kpi_key,
                                              KpiTarget.location_id.is_(None) if body.location_id is None
                                              else KpiTarget.location_id == body.location_id).with_for_update())
    old = _num(t.value) if t else None
    if t is None:
        t = KpiTarget(kpi_key=body.kpi_key, location_id=body.location_id, value=body.value)
        ctx.db.add(t)
    t.value, t.updated_by_employee_id = body.value, ctx.principal.employee_id
    ctx.db.flush()
    audit(ctx, "analytics.target_set", entity_type="kpi_target", entity_id=t.id, location_id=body.location_id,
          data={"kpi_key": body.kpi_key, "location_id": str(body.location_id) if body.location_id else None,
                "old": old, "new": float(body.value)})
    ctx.db.commit()
    return _target_out(t, _names(ctx, [t.updated_by_employee_id]))


@router.delete("/targets/{target_id}", status_code=204)
def remove_target(target_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    t = ctx.db.get(KpiTarget, target_id)
    if t is None or not _visible(ctx, t.location_id):
        raise NotFound("Target not found")
    _kpi(ctx, t.kpi_key)
    _location(ctx, t.location_id)
    audit(ctx, "analytics.target_removed", entity_type="kpi_target", entity_id=t.id, location_id=t.location_id,
          data={"kpi_key": t.kpi_key, "location_id": str(t.location_id) if t.location_id else None,
                "old": _num(t.value), "new": None})
    ctx.db.delete(t)
    ctx.db.commit()


@router.get("/targets/history")
def target_history(kpi_key: str | None = None, limit: int = Query(100, ge=1, le=500), ctx: Ctx = Depends(view)):
    """Who changed which target, when, from what to what (from the audit log)."""
    q = select(AuditLog).where(AuditLog.action.in_(["analytics.target_set", "analytics.target_removed"]))
    if kpi_key:
        q = q.where(AuditLog.data["kpi_key"].astext == kpi_key)
    out = []
    logs = ctx.db.scalars(q.order_by(AuditLog.created_at.desc()).limit(limit)).all()
    names = _names(ctx, [a.actor_employee_id for a in logs])
    for a in logs:
        d = a.data or {}
        k = kpis.KPIS.get(d.get("kpi_key", ""))
        lid = uuid.UUID(d["location_id"]) if d.get("location_id") else None
        if k is None or not kpis.allowed(k, ctx.principal.permissions) or not _visible(ctx, lid):
            continue
        out.append({"at": a.created_at, "kpi_key": k.key, "label": k.label, "unit": k.unit, "location_id": lid,
                    "old": d.get("old"), "new": d.get("new"), "by": names.get(a.actor_employee_id, ""),
                    "removed": a.action == "analytics.target_removed"})
    return out


# ---------- KPI labels, visibility and order ----------
class KpiSettingIn(BaseModel):
    kpi_key: str
    label: str | None = Field(default=None, max_length=80)
    hidden: bool = False
    position: int | None = Field(default=None, ge=0, le=1000)


class KpiSettingsIn(BaseModel):
    items: list[KpiSettingIn] = Field(max_length=200)


@router.put("/kpi-settings")
def save_kpi_settings(body: KpiSettingsIn, ctx: Ctx = Depends(manage)):
    """The business's own KPI names, which KPIs dashboards hide, and their order. Definitions do not change."""
    existing = {s.kpi_key: s for s in ctx.db.scalars(select(KpiSetting))}
    changed = []
    for it in body.items:
        if it.kpi_key not in kpis.KPIS:
            raise AppError(f"Unknown KPI {it.kpi_key!r}", code="unknown_kpi")
        label = (it.label or "").strip() or None
        if label == kpis.KPIS[it.kpi_key].label:
            label = None
        s = existing.get(it.kpi_key)
        if s is None:
            if label is None and not it.hidden and it.position is None:
                continue
            s = KpiSetting(kpi_key=it.kpi_key)
            ctx.db.add(s)
        if (s.label, bool(s.hidden), s.position) != (label, it.hidden, it.position):
            changed.append({"kpi_key": it.kpi_key, "label": label, "hidden": it.hidden, "position": it.position})
        s.label, s.hidden, s.position = label, it.hidden, it.position
    if changed:
        audit(ctx, "analytics.kpi_settings_changed", entity_type="kpi_settings", data={"changes": changed[:100]})
    ctx.db.commit()
    return {"changed": len(changed)}


# ---------- my dashboard ----------
class PreferencesIn(BaseModel):
    cards: list[str] | None = Field(default=None, max_length=40)
    filters: dict = Field(default_factory=dict)

    @field_validator("filters")
    @classmethod
    def _filters(cls, v: dict) -> dict:
        allowed = {"period": PRESETS, "compare": COMPARISONS}
        out = {}
        for k, choices in allowed.items():
            if v.get(k) is not None:
                if v[k] not in choices:
                    raise ValueError(f"Unknown {k} {v[k]!r}")
                out[k] = v[k]
        if v.get("location_ids") is not None:
            out["location_ids"] = [str(uuid.UUID(str(x))) for x in v["location_ids"]][:50]
        return out


@router.get("/preferences")
def get_preferences(ctx: Ctx = Depends(view)):
    pref = ctx.db.get(DashboardPreference, ctx.principal.employee_id) if ctx.principal.employee_id else None
    return {"cards": pref.cards if pref else None, "filters": pref.filters if pref else {}}


@router.put("/preferences")
def save_preferences(body: PreferencesIn, ctx: Ctx = Depends(view)):
    if ctx.principal.employee_id is None:
        raise Forbidden("Sign in as an employee")
    cards = None
    if body.cards is not None:
        cards = [k for k in dict.fromkeys(body.cards) if k in kpis.KPIS]
        if not cards:
            cards = None
    pref = ctx.db.get(DashboardPreference, ctx.principal.employee_id)
    if pref is None:
        pref = DashboardPreference(employee_id=ctx.principal.employee_id)
        ctx.db.add(pref)
    pref.cards, pref.filters = cards, body.filters
    ctx.db.commit()
    return {"cards": pref.cards, "filters": pref.filters}


# ---------- saved views ----------
class SavedQuery(BaseModel):
    location_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    preset: str = "last_7_days"
    start: date | None = None
    end: date | None = None
    compare: str = "previous"
    channels: list[str] = Field(default_factory=list)
    employee_id: uuid.UUID | None = None

    @field_validator("preset")
    @classmethod
    def _preset(cls, v: str) -> str:
        if v not in PRESETS:
            raise ValueError(f"Unknown period {v!r}")
        return v

    @field_validator("compare")
    @classmethod
    def _compare(cls, v: str) -> str:
        if v not in COMPARISONS or v == "custom":
            raise ValueError(f"Comparison {v!r} cannot be saved")
        return v


class SavedReportIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    report: ReportName
    query: SavedQuery = Field(default_factory=SavedQuery)
    shared: bool = False


def _check_report(ctx: Ctx, report: str, q: SavedQuery) -> None:
    """The user must be able to open the report with these filters now."""
    for p in scheduled.REPORT_PERMS.get(report, []):
        ctx.principal.require(p)
    if len(q.location_ids) != 1:
        ctx.principal.require(P.ANALYTICS_COMPARE)
    for lid in q.location_ids:
        ctx.principal.require_location(lid)
    if q.employee_id:
        ctx.principal.require(P.ANALYTICS_LABOUR)


def _sched_out(s: ReportSchedule, names: dict) -> dict:
    return {"id": s.id, "saved_report_id": s.saved_report_id, "frequency": s.frequency.value, "weekday": s.weekday,
            "day_of_month": s.day_of_month, "send_hour": s.send_hour, "format": s.format,
            "recipients": [{"id": r, "name": names.get(uuid.UUID(r), "")} for r in s.recipient_ids or []],
            "is_active": s.is_active, "next_run_at": s.next_run_at, "last_run_at": s.last_run_at,
            "last_error": s.last_error, "created_by": names.get(s.created_by_employee_id, "")}


def _can_open(ctx: Ctx, r: SavedReport) -> bool:
    try:
        _check_report(ctx, r.report, SavedQuery.model_validate(r.query or {}))
    except (Forbidden, ValueError):
        return False
    return True


def _saved_out(ctx: Ctx, r: SavedReport, scheds: list[ReportSchedule], names: dict) -> dict:
    return {"id": r.id, "name": r.name, "report": r.report, "query": r.query, "shared": r.shared,
            "owner": names.get(r.employee_id, ""), "mine": r.employee_id == ctx.principal.employee_id,
            "updated_at": r.updated_at, "schedules": [_sched_out(s, names) for s in scheds]}


@router.get("/saved-reports")
def list_saved(ctx: Ctx = Depends(view)):
    """My saved views, and the ones others shared that I can open."""
    me = ctx.principal.employee_id
    rows = [r for r in ctx.db.scalars(select(SavedReport).order_by(SavedReport.name))
            if r.employee_id == me or (r.shared and _can_open(ctx, r))]
    scheds = ctx.db.scalars(select(ReportSchedule).where(ReportSchedule.saved_report_id.in_([r.id for r in rows]))
                            .order_by(ReportSchedule.created_at)).all() if rows else []
    see_all = ctx.principal.has(P.ANALYTICS_MANAGE)
    by: dict = {}
    for s in scheds:
        if see_all or s.created_by_employee_id == me:
            by.setdefault(s.saved_report_id, []).append(s)
    ids = [r.employee_id for r in rows] + [s.created_by_employee_id for s in scheds]
    ids += [uuid.UUID(x) for s in scheds for x in s.recipient_ids or []]
    names = _names(ctx, ids)
    return [_saved_out(ctx, r, by.get(r.id, []), names) for r in rows]


@router.post("/saved-reports", status_code=201)
def create_saved(body: SavedReportIn, ctx: Ctx = Depends(view)):
    _check_report(ctx, body.report, body.query)
    r = SavedReport(employee_id=ctx.principal.employee_id, name=body.name.strip(), report=body.report,
                    query=body.query.model_dump(mode="json"), shared=body.shared)
    ctx.db.add(r)
    ctx.db.commit()
    return _saved_out(ctx, r, [], _names(ctx, [r.employee_id]))


def _own_saved(ctx: Ctx, saved_id: uuid.UUID) -> SavedReport:
    r = ctx.db.get(SavedReport, saved_id)
    if r is None or (r.employee_id != ctx.principal.employee_id and not (r.shared and _can_open(ctx, r))):
        raise NotFound("Saved report not found")
    if r.employee_id != ctx.principal.employee_id and not ctx.principal.has(P.ANALYTICS_MANAGE):
        raise Forbidden("Only its owner can change this saved report", code="not_owner")
    return r


@router.put("/saved-reports/{saved_id}")
def update_saved(saved_id: uuid.UUID, body: SavedReportIn, ctx: Ctx = Depends(view)):
    r = _own_saved(ctx, saved_id)
    _check_report(ctx, body.report, body.query)
    r.name, r.report, r.query, r.shared = body.name.strip(), body.report, body.query.model_dump(mode="json"), \
        body.shared
    ctx.db.commit()
    return {"id": r.id}


@router.delete("/saved-reports/{saved_id}", status_code=204)
def delete_saved(saved_id: uuid.UUID, ctx: Ctx = Depends(view)):
    ctx.db.delete(_own_saved(ctx, saved_id))
    ctx.db.commit()


# ---------- schedules ----------
class ScheduleIn(BaseModel):
    saved_report_id: uuid.UUID
    frequency: ScheduleFrequency
    weekday: int | None = Field(default=None, ge=0, le=6)
    day_of_month: int | None = Field(default=None, ge=1, le=28)
    send_hour: int = Field(default=7, ge=0, le=23)
    format: Literal["pdf", "xlsx", "csv", "none"] = "pdf"
    recipient_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    is_active: bool = True


def _apply_schedule(ctx: Ctx, s: ReportSchedule, body: ScheduleIn, saved: SavedReport) -> None:
    me = ctx.principal.employee_id
    rec = list(dict.fromkeys(body.recipient_ids)) or ([me] if me else [])
    if any(x != me for x in rec):
        ctx.principal.require(P.ANALYTICS_MANAGE)
    if body.format != "none":
        ctx.principal.require(P.ANALYTICS_EXPORT)
    for x in rec:
        e = ctx.db.get(Employee, x)
        if e is None:
            raise NotFound("Recipient not found")
        if not e.email:
            raise AppError(f"{emp_name(e)} has no email address", code="recipient_no_email")
    _check_report(ctx, saved.report, SavedQuery.model_validate(saved.query or {}))
    s.saved_report_id, s.frequency, s.send_hour, s.format = saved.id, body.frequency, body.send_hour, body.format
    s.weekday = body.weekday if body.frequency == ScheduleFrequency.WEEKLY else None
    s.day_of_month = body.day_of_month if body.frequency == ScheduleFrequency.MONTHLY else None
    if body.frequency == ScheduleFrequency.WEEKLY and s.weekday is None:
        s.weekday = 0
    if body.frequency == ScheduleFrequency.MONTHLY and s.day_of_month is None:
        s.day_of_month = 1
    s.recipient_ids, s.is_active = [str(x) for x in rec], body.is_active
    s.next_run_at = scheduled.next_run(s, scheduled.schedule_tz(ctx.db, saved), utcnow())


def _schedule(ctx: Ctx, schedule_id: uuid.UUID) -> ReportSchedule:
    s = ctx.db.get(ReportSchedule, schedule_id)
    if s is None or (s.created_by_employee_id != ctx.principal.employee_id
                     and not ctx.principal.has(P.ANALYTICS_MANAGE)):
        raise NotFound("Schedule not found")
    return s


@router.post("/schedules", status_code=201, dependencies=[ADVANCED])
def create_schedule(body: ScheduleIn, ctx: Ctx = Depends(view)):
    saved = _own_saved(ctx, body.saved_report_id)
    s = ReportSchedule(created_by_employee_id=ctx.principal.employee_id)
    _apply_schedule(ctx, s, body, saved)
    ctx.db.add(s)
    ctx.db.flush()
    audit(ctx, "analytics.schedule_created", entity_type="report_schedule", entity_id=s.id,
          data={"saved_report": saved.name, "frequency": s.frequency.value, "recipients": s.recipient_ids})
    ctx.db.commit()
    return _sched_out(s, _names(ctx, [s.created_by_employee_id, *[uuid.UUID(x) for x in s.recipient_ids]]))


@router.put("/schedules/{schedule_id}", dependencies=[ADVANCED])
def update_schedule(schedule_id: uuid.UUID, body: ScheduleIn, ctx: Ctx = Depends(view)):
    s = _schedule(ctx, schedule_id)
    saved = ctx.db.get(SavedReport, body.saved_report_id)
    if saved is None:
        raise NotFound("Saved report not found")
    _apply_schedule(ctx, s, body, saved)
    audit(ctx, "analytics.schedule_changed", entity_type="report_schedule", entity_id=s.id,
          data={"frequency": s.frequency.value, "recipients": s.recipient_ids, "active": s.is_active})
    ctx.db.commit()
    return _sched_out(s, _names(ctx, [s.created_by_employee_id, *[uuid.UUID(x) for x in s.recipient_ids]]))


@router.delete("/schedules/{schedule_id}", status_code=204, dependencies=[ADVANCED])
def delete_schedule(schedule_id: uuid.UUID, ctx: Ctx = Depends(view)):
    s = _schedule(ctx, schedule_id)
    audit(ctx, "analytics.schedule_removed", entity_type="report_schedule", entity_id=s.id)
    ctx.db.delete(s)
    ctx.db.commit()


@router.post("/schedules/{schedule_id}/send-now", dependencies=[ADVANCED])
def send_now(schedule_id: uuid.UUID, ctx: Ctx = Depends(view)):
    """Build the report and queue its emails now (the next scheduled time does not change)."""
    s = _schedule(ctx, schedule_id)
    n = scheduled.deliver(ctx.db, s)
    ctx.db.commit()
    # without SMTP on the server the messages are recorded as skipped: nothing is pretended to be sent
    return {"queued": n, "last_error": s.last_error, "email_configured": get_settings().email_configured}


@router.get("/recipients")
def recipients(ctx: Ctx = Depends(view)):
    """People who can receive analytics emails (active, with an email address and analytics.view)."""
    if not ctx.principal.has(P.ANALYTICS_MANAGE):
        e = ctx.principal.employee
        return [{"id": e.id, "name": emp_name(e), "email": e.email}] if e and e.email else []
    out = []
    for e in ctx.db.scalars(select(Employee).where(Employee.is_active.is_(True), Employee.email.is_not(None))
                            .order_by(Employee.first_name)):
        if P.ANALYTICS_VIEW in (e.role.permissions or []):
            out.append({"id": e.id, "name": emp_name(e), "email": e.email, "role": e.role.name})
    return out


# ---------- saved comparison periods ----------
class PeriodIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    start_day: date
    end_day: date


@router.get("/comparison-periods")
def list_periods(ctx: Ctx = Depends(view)):
    return [{"id": p.id, "name": p.name, "start_day": p.start_day, "end_day": p.end_day}
            for p in ctx.db.scalars(select(SavedComparisonPeriod).order_by(SavedComparisonPeriod.start_day.desc()))]


@router.post("/comparison-periods", status_code=201)
def create_period(body: PeriodIn, ctx: Ctx = Depends(view)):
    if body.end_day < body.start_day:
        raise AppError("The end date is before the start date", code="invalid_period")
    if (body.end_day - body.start_day).days > 366:
        raise AppError("Choose a period of up to a year", code="invalid_period")
    p = SavedComparisonPeriod(name=body.name.strip(), start_day=body.start_day, end_day=body.end_day,
                              created_by_employee_id=ctx.principal.employee_id)
    ctx.db.add(p)
    ctx.db.commit()
    return {"id": p.id, "name": p.name, "start_day": p.start_day, "end_day": p.end_day}


@router.delete("/comparison-periods/{period_id}", status_code=204)
def delete_period(period_id: uuid.UUID, ctx: Ctx = Depends(view)):
    p = ctx.db.get(SavedComparisonPeriod, period_id)
    if p is None:
        raise NotFound("Comparison period not found")
    if p.created_by_employee_id != ctx.principal.employee_id:
        ctx.principal.require(P.ANALYTICS_MANAGE)
    ctx.db.delete(p)
    ctx.db.commit()


# ---------- marketing spend ----------
class SpendIn(BaseModel):
    location_id: uuid.UUID
    month: date
    amount_cents: int = Field(ge=0, le=10**10)
    note: str | None = Field(default=None, max_length=200)


def _spend_out(m: MarketingSpend) -> dict:
    return {"id": m.id, "location_id": m.location_id, "month": m.month, "amount_cents": m.amount_cents,
            "note": m.note}


@router.get("/marketing-spend")
def list_spend(location_id: uuid.UUID | None = None, ctx: Ctx = Depends(require(P.ANALYTICS_FINANCIAL))):
    q = select(MarketingSpend).order_by(MarketingSpend.month.desc())
    if location_id:
        ctx.principal.require_location(location_id)
        q = q.where(MarketingSpend.location_id == location_id)
    return [_spend_out(m) for m in ctx.db.scalars(q) if ctx.principal.can_access_location(m.location_id)]


@router.put("/marketing-spend")
def set_spend(body: SpendIn, ctx: Ctx = Depends(require(P.ANALYTICS_FINANCIAL, P.ANALYTICS_MANAGE))):
    """Marketing spend for one location and calendar month (used for customer acquisition cost)."""
    _location(ctx, body.location_id)
    month = body.month.replace(day=1)
    m = ctx.db.scalar(select(MarketingSpend).where(MarketingSpend.location_id == body.location_id,
                                                   MarketingSpend.month == month).with_for_update())
    old = m.amount_cents if m else None
    if m is None:
        m = MarketingSpend(location_id=body.location_id, month=month, amount_cents=body.amount_cents)
        ctx.db.add(m)
    m.amount_cents, m.note = body.amount_cents, (body.note or "").strip() or None
    ctx.db.flush()
    audit(ctx, "analytics.marketing_spend_set", entity_type="marketing_spend", entity_id=m.id,
          location_id=body.location_id, data={"month": str(month), "old": old, "new": body.amount_cents})
    ctx.db.commit()
    return _spend_out(m)


@router.delete("/marketing-spend/{spend_id}", status_code=204)
def delete_spend(spend_id: uuid.UUID, ctx: Ctx = Depends(require(P.ANALYTICS_FINANCIAL, P.ANALYTICS_MANAGE))):
    m = ctx.db.get(MarketingSpend, spend_id)
    if m is None or not ctx.principal.can_access_location(m.location_id):
        raise NotFound("Marketing spend not found")
    audit(ctx, "analytics.marketing_spend_removed", entity_type="marketing_spend", entity_id=m.id,
          location_id=m.location_id, data={"month": str(m.month), "old": m.amount_cents})
    ctx.db.delete(m)
    ctx.db.commit()


# ---------- alert rules ----------
class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kpi_key: str
    location_id: uuid.UUID | None = None
    condition: AlertCondition
    threshold: Decimal = Field(ge=-10**11, le=10**11)
    scope: AlertScope = AlertScope.DAY_CLOSE
    severity: AlertSeverity = AlertSeverity.WARNING
    email: bool = False
    recipient_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    is_active: bool = True


def _rule_out(r: AlertRule, names: dict) -> dict:
    k = kpis.KPIS.get(r.kpi_key)
    return {"id": r.id, "name": r.name, "kpi_key": r.kpi_key, "kpi_label": k.label if k else r.kpi_key,
            "unit": k.unit if k else None, "location_id": r.location_id, "condition": r.condition.value,
            "threshold": _num(r.threshold), "scope": r.scope.value, "severity": r.severity.value, "email": r.email,
            "recipients": [{"id": x, "name": names.get(uuid.UUID(x), "")} for x in r.recipient_ids or []],
            "is_active": r.is_active, "checked_at": r.checked_at}


def _apply_rule(ctx: Ctx, r: AlertRule, body: RuleIn) -> None:
    _kpi(ctx, body.kpi_key)
    _location(ctx, body.location_id)
    if body.email and not body.recipient_ids:
        raise AppError("Choose who receives the alert email", code="recipients_required")
    for x in body.recipient_ids:
        e = ctx.db.get(Employee, x)
        if e is None:
            raise NotFound("Recipient not found")
        if not e.email:
            raise AppError(f"{emp_name(e)} has no email address", code="recipient_no_email")
    r.name, r.kpi_key, r.location_id, r.condition = body.name.strip(), body.kpi_key, body.location_id, body.condition
    r.threshold, r.scope, r.severity, r.email = body.threshold, body.scope, body.severity, body.email
    r.recipient_ids, r.is_active = [str(x) for x in dict.fromkeys(body.recipient_ids)], body.is_active


@router.get("/alert-rules", dependencies=[ADVANCED])
def list_rules(ctx: Ctx = Depends(view)):
    rows = [r for r in ctx.db.scalars(select(AlertRule).order_by(AlertRule.name))
            if _visible(ctx, r.location_id) and r.kpi_key in kpis.KPIS
            and kpis.allowed(kpis.KPIS[r.kpi_key], ctx.principal.permissions)]
    names = _names(ctx, [uuid.UUID(x) for r in rows for x in r.recipient_ids or []])
    return [_rule_out(r, names) for r in rows]


@router.post("/alert-rules", status_code=201, dependencies=[ADVANCED])
def create_rule(body: RuleIn, ctx: Ctx = Depends(manage)):
    r = AlertRule(created_by_employee_id=ctx.principal.employee_id)
    _apply_rule(ctx, r, body)
    ctx.db.add(r)
    ctx.db.flush()
    audit(ctx, "analytics.alert_rule_created", entity_type="alert_rule", entity_id=r.id, location_id=r.location_id,
          data=body.model_dump(mode="json"))
    ctx.db.commit()
    return _rule_out(r, _names(ctx, body.recipient_ids))


def _rule(ctx: Ctx, rule_id: uuid.UUID) -> AlertRule:
    r = ctx.db.get(AlertRule, rule_id)
    if r is None or not _visible(ctx, r.location_id):
        raise NotFound("Alert rule not found")
    _location(ctx, r.location_id)
    return r


@router.put("/alert-rules/{rule_id}", dependencies=[ADVANCED])
def update_rule(rule_id: uuid.UUID, body: RuleIn, ctx: Ctx = Depends(manage)):
    r = _rule(ctx, rule_id)
    before = (r.kpi_key, r.location_id, r.condition, r.threshold, r.scope)
    _apply_rule(ctx, r, body)
    if before != (r.kpi_key, r.location_id, r.condition, r.threshold, r.scope):
        # a different test: close what the old one opened so the new one can fire on its own terms
        for ev in ctx.db.scalars(select(AlertEvent).where(AlertEvent.rule_id == r.id,
                                                          AlertEvent.resolved_at.is_(None))):
            ev.resolved_at = utcnow()
    audit(ctx, "analytics.alert_rule_changed", entity_type="alert_rule", entity_id=r.id, location_id=r.location_id,
          data=body.model_dump(mode="json"))
    ctx.db.commit()
    return _rule_out(r, _names(ctx, body.recipient_ids))


@router.delete("/alert-rules/{rule_id}", status_code=204, dependencies=[ADVANCED])
def delete_rule(rule_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    r = _rule(ctx, rule_id)
    audit(ctx, "analytics.alert_rule_removed", entity_type="alert_rule", entity_id=r.id, location_id=r.location_id,
          data={"name": r.name, "kpi_key": r.kpi_key})
    ctx.db.delete(r)
    ctx.db.commit()


# ---------- alerts ----------
def _event_out(ev: AlertEvent, rules: dict, locs: dict, names: dict) -> dict:
    k = kpis.KPIS.get(ev.kpi_key)
    rule = rules.get(ev.rule_id)
    return {"id": ev.id, "rule_id": ev.rule_id, "rule_name": rule.name if rule else "",
            "scope": rule.scope.value if rule else None, "location_id": ev.location_id,
            "location_name": locs.get(ev.location_id, ""), "business_day": ev.business_day, "kpi_key": ev.kpi_key,
            "kpi_label": k.label if k else ev.kpi_key, "unit": k.unit if k else None, "value": _num(ev.value),
            "last_value": _num(ev.last_value), "threshold": _num(ev.threshold), "severity": ev.severity.value,
            "message": ev.message, "fired_at": ev.fired_at, "resolved_at": ev.resolved_at,
            "acknowledged_at": ev.acknowledged_at, "acknowledged_by": names.get(ev.acknowledged_by_employee_id)}


def visible_events(ctx: Ctx, q) -> list[AlertEvent]:  # noqa: ANN001
    return [ev for ev in ctx.db.scalars(q) if ctx.principal.can_access_location(ev.location_id)
            and ev.kpi_key in kpis.KPIS and kpis.allowed(kpis.KPIS[ev.kpi_key], ctx.principal.permissions)]


@router.get("/alerts", dependencies=[ADVANCED])
def list_alerts(status: Literal["open", "unacknowledged", "all"] = "all", location_id: uuid.UUID | None = None,
                limit: int = Query(100, ge=1, le=500), ctx: Ctx = Depends(view)):
    q = select(AlertEvent).order_by(AlertEvent.fired_at.desc()).limit(limit)
    if status == "open":
        q = q.where(AlertEvent.resolved_at.is_(None))
    elif status == "unacknowledged":
        q = q.where(AlertEvent.acknowledged_at.is_(None))
    if location_id:
        ctx.principal.require_location(location_id)
        q = q.where(AlertEvent.location_id == location_id)
    rows = visible_events(ctx, q)
    rules = {r.id: r for r in ctx.db.scalars(select(AlertRule).where(AlertRule.id.in_({e.rule_id for e in rows})))}
    locs = {loc.id: loc.name for loc in ctx.db.scalars(select(Location))}
    names = _names(ctx, [e.acknowledged_by_employee_id for e in rows])
    return [_event_out(e, rules, locs, names) for e in rows]


@router.post("/alerts/{event_id}/acknowledge", dependencies=[ADVANCED])
def acknowledge(event_id: uuid.UUID, ctx: Ctx = Depends(view)):
    ev = ctx.db.get(AlertEvent, event_id)
    if ev is None or not ctx.principal.can_access_location(ev.location_id):
        raise NotFound("Alert not found")
    _kpi(ctx, ev.kpi_key)
    if ev.acknowledged_at is not None:
        raise Conflict("This alert was already acknowledged", code="already_acknowledged")
    ev.acknowledged_at, ev.acknowledged_by_employee_id = utcnow(), ctx.principal.employee_id
    audit(ctx, "analytics.alert_acknowledged", entity_type="alert_event", entity_id=ev.id,
          location_id=ev.location_id, data={"message": ev.message})
    ctx.db.commit()
    return {"id": ev.id, "acknowledged_at": ev.acknowledged_at}


# ---------- stored day-close values ----------
@router.get("/measurements")
def measurements(location_id: uuid.UUID, kpi_key: list[str] = Query(default=[]), start: date | None = None,
                 end: date | None = None, ctx: Ctx = Depends(view)):
    """Each closed business day's KPI values at a location, as the background worker stored them."""
    ctx.principal.require_location(location_id)
    keys = [k for k in (kpi_key or list(kpis.KPIS)) if k in kpis.KPIS
            and kpis.allowed(kpis.KPIS[k], ctx.principal.permissions)]
    q = select(KpiMeasurement).where(KpiMeasurement.location_id == location_id, KpiMeasurement.kpi_key.in_(keys))
    if start:
        q = q.where(KpiMeasurement.business_day >= start)
    if end:
        q = q.where(KpiMeasurement.business_day <= end)
    q = q.order_by(KpiMeasurement.business_day, KpiMeasurement.kpi_key).limit(20000)
    return [{"business_day": m.business_day, "kpi_key": m.kpi_key, "value": _num(m.value),
             "completeness_percent": _num(m.completeness), "computed_at": m.computed_at} for m in ctx.db.scalars(q)]

