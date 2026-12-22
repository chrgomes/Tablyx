"""Phase 7c reports: the locations comparison, the daily summary email, and scheduled delivery of saved reports.

A schedule runs as the employee who created it, with that person's permissions and locations at the time it runs,
and is sent only to recipients who could open the same report themselves (active, with an email address, the
report's permissions and every location in it). Files are attached only for recipients allowed to export."""
import logging
import uuid
from calendar import monthrange
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import Ctx, load_principal, utcnow
from app.core.errors import AppError
from app.core.permissions import P
from app.models import AlertEvent, Location, ReportSchedule, SavedReport
from app.models.enums import OrderChannel, ScheduleFrequency
from app.modules.analytics import alerts, customers, exports, insights, kpis, operations, service
from app.modules.analytics.business_day import Hours
from app.modules.analytics.facts import Catalog, Filters, collect
from app.modules.analytics.operations import col, table

log = logging.getLogger(__name__)

COMPARE_KEYS = ["net_sales", "transactions", "average_transaction", "guests", "average_per_guest", "gross_profit",
                "food_cost_percent", "labour_cost_percent", "prime_cost_percent", "sales_per_labour_hour",
                "average_ticket_minutes", "void_percent", "new_customers", "customer_acquisition_cost"]
SUMMARY_KEYS = ["net_sales", "transactions", "average_transaction", "guests", "labour_cost_percent",
                "food_cost_percent", "average_ticket_minutes", "void_percent"]
TITLES = {"dashboard": "KPI dashboard", "sales": "Sales report", "financial": "Financial performance (estimates)",
          "kitchen": "Kitchen performance", "menu": "Menu engineering", "inventory": "Inventory and food cost",
          "front_of_house": "Front of house", "labour": "Labour: scheduled vs actual",
          "locations": "Locations comparison", "daily_summary": "Daily summary",
          "customers": "Customer analytics"}
# what each report needs beyond analytics.view
REPORT_PERMS: dict[str, list[str]] = {"financial": [P.ANALYTICS_FINANCIAL], "menu": [P.ANALYTICS_FINANCIAL],
                                      "inventory": [P.ANALYTICS_FINANCIAL], "labour": [P.ANALYTICS_LABOUR],
                                      "locations": [P.ANALYTICS_COMPARE], "customers": [P.ANALYTICS_CUSTOMERS]}
SCHEDULE_PERIOD = {ScheduleFrequency.DAILY: "yesterday", ScheduleFrequency.WEEKLY: "last_week",
                   ScheduleFrequency.MONTHLY: "last_month"}


# ---------- locations comparison ----------
def locations(ctx: Ctx, r: service.Run) -> dict:
    """Each location side by side for the same period, with the combined total. Needs analytics.compare."""
    ctx.principal.require(P.ANALYTICS_COMPARE)
    keys = [k for k in COMPARE_KEYS if kpis.allowed(kpis.KPIS[k], r.perms)]
    f = Filters(r.query.channels, r.query.employee_id, r.query.stop_id)
    catalog = Catalog.load(ctx.db)
    rows = []
    for loc in r.locations:
        w, days = service._windows([loc], r.period, now=r.generated_at)
        facts = collect(ctx.db, w, f, catalog=catalog, business_days=days)
        cards = r.layout.decorate(kpis.cards(keys, facts, None, r.perms), [loc], facts.business_days)
        rows.append({"location": loc.name, "location_id": loc.id, "open_days": facts.business_days}
                    | {c["key"]: c["value"] for c in cards}
                    | {f"{c['key']}__status": c["target_status"] for c in cards})
    total = r.cards(keys)
    rows.append({"location": "All locations", "location_id": None, "open_days": r.cur.business_days, "total": True}
                | {c["key"]: c["value"] for c in total})
    labels = {c["key"]: c["label"] for c in total}
    columns = [col("location", "Location"), col("open_days", "Open days", "count")] + [
        col(k, labels[k], kpis.KPIS[k].unit) for k in keys]
    return {**r.meta(), "totals": total, "summary": [],
            "tables": [table("locations", "Locations side by side", columns, rows,
                             "Each location over its own business days. Amounts and counts add up to the total; "
                             "rates and averages are worked out again over all locations.")]}


# ---------- daily summary ----------
def daily_summary(ctx: Ctx, location_ids: tuple[uuid.UUID, ...]) -> dict:
    """Yesterday at each location against the same weekday a week earlier, with targets and alerts."""
    locs = service.locations_for(ctx, location_ids)
    out_locs, rows = [], []
    for loc in locs:
        day = Hours.of(loc).day_of(utcnow()) - timedelta(days=1)
        r = service.run(ctx, service.Query(location_ids=(loc.id,), preset="custom", start=day, end=day,
                                           compare="custom", compare_start=day - timedelta(days=7),
                                           compare_end=day - timedelta(days=7)))
        cards = r.cards(SUMMARY_KEYS)
        fired = ctx.db.scalars(select(AlertEvent).where(
            AlertEvent.location_id == loc.id, AlertEvent.fired_at >= r.generated_at - timedelta(days=1))
            .order_by(AlertEvent.fired_at)).all()
        unusual = [i for i in insights.stored(ctx.db, [loc.id], ctx.principal.permissions, since=day)
                   if i.business_day == day]
        out_locs.append({"id": loc.id, "name": loc.name, "business_day": day, "cards": cards,
                         "open": Hours.of(loc).is_open_day(day),
                         "alerts": [{"message": a.message, "severity": a.severity.value} for a in fired],
                         "insights": [{"title": i.title, "detail": i.detail, "severity": i.severity.value}
                                      for i in unusual]})
        for c in cards:
            rows.append({"location": loc.name, "kpi": c["label"], "value": alerts.fmt(c["value"], c["unit"]),
                         "previous": alerts.fmt(c["previous"], c["unit"]), "change": c["change_percent"],
                         "target": alerts.fmt(c["target"], c["unit"]) if c["target"] is not None else "",
                         "status": {"met": "Met", "missed": "Missed"}.get(c["target_status"] or "", "")})
    first = out_locs[0]["business_day"]
    return {"locations": [{"id": x["id"], "name": x["name"]} for x in out_locs],
            "period": {"preset": "yesterday", "start": first, "end": first, "days": 1, "partial": False},
            "comparison": {"mode": "custom", "start": first - timedelta(days=7), "end": first - timedelta(days=7),
                           "days": 1},
            "filters": {"channels": [], "employee_id": None}, "generated_at": utcnow(),
            "by_location": None, "summary_locations": out_locs, "totals": [], "summary": [],
            "tables": [table("summary", "Yesterday vs the same day last week",
                             [col("location", "Location"), col("kpi", "KPI"), col("value", "Yesterday"),
                              col("previous", "Same day last week"), col("change", "Change %", "percent"),
                              col("target", "Target"), col("status", "Target met?")], rows)]}


def summary_text(data: dict) -> str:
    lines = []
    for loc in data["summary_locations"]:
        lines.append(f"{loc['name']}, {loc['business_day']:%A %B %-d}" + ("" if loc["open"] else " (closed)"))
        for c in loc["cards"]:
            if c["value"] is None:
                continue
            s = f"  {c['label']}: {alerts.fmt(c['value'], c['unit'])}"
            if c["change_percent"] is not None:
                s += f" ({c['change_percent']:+.1f}% vs last week)"
            if c["target_status"]:
                s += f", target {alerts.fmt(c['target'], c['unit'])} {c['target_status']}"
            lines.append(s)
        for a in loc["alerts"]:
            lines.append(f"  Alert ({a['severity']}): {a['message']}")
        for i in loc.get("insights") or []:
            lines.append(f"  Unusual: {i['detail']}")
        lines.append("")
    return "\n".join(lines)


# ---------- building any saved report ----------
def query_of(saved: SavedReport) -> service.Query:
    """The saved filters, with the period the schedule calls for set by the caller."""
    q = saved.query or {}
    try:
        return service.Query(location_ids=tuple(uuid.UUID(x) for x in q.get("location_ids") or []),
                             preset=q.get("preset") or "last_7_days",
                             start=date.fromisoformat(q["start"]) if q.get("start") else None,
                             end=date.fromisoformat(q["end"]) if q.get("end") else None,
                             compare=q.get("compare") or "previous",
                             channels=tuple(OrderChannel(c) for c in q.get("channels") or []),
                             employee_id=uuid.UUID(q["employee_id"]) if q.get("employee_id") else None)
    except (ValueError, TypeError, KeyError) as e:
        raise AppError(f"The saved report's filters are not valid: {e}", code="invalid_saved_report") from None


def build(ctx: Ctx, report: str, q: service.Query) -> tuple[service.Run | None, dict]:
    if report == "daily_summary":
        return None, daily_summary(ctx, q.location_ids)
    for p in REPORT_PERMS.get(report, []):
        ctx.principal.require(p)
    r = service.run(ctx, q)
    fn = REPORTS[report]
    return r, fn(ctx, r)


REPORTS = {"dashboard": service.dashboard, "sales": service.sales, "financial": service.financial,
           **operations.REPORTS, "locations": locations, "customers": customers.report}


# ---------- schedules ----------
def next_run(s: ReportSchedule, tz: ZoneInfo, after: datetime) -> datetime:
    """The next send time strictly after ``after``, at ``send_hour`` local time."""
    local = after.astimezone(tz)
    d = local.date()
    for _ in range(400):
        ok = (s.frequency == ScheduleFrequency.DAILY
              or (s.frequency == ScheduleFrequency.WEEKLY and d.weekday() == (s.weekday or 0))
              or (s.frequency == ScheduleFrequency.MONTHLY
                  and d.day == min(s.day_of_month or 1, monthrange(d.year, d.month)[1])))
        if ok:
            at = datetime.combine(d, time(s.send_hour), tz)
            if at > after:
                return at
        d += timedelta(days=1)
    raise AppError("Could not work out the next send time", code="invalid_schedule")


def schedule_tz(db: Session, saved: SavedReport) -> ZoneInfo:
    ids = (saved.query or {}).get("location_ids") or []
    loc = db.get(Location, uuid.UUID(ids[0])) if ids else None
    loc = loc or db.scalar(select(Location).where(Location.is_active.is_(True)).order_by(Location.name))
    return ZoneInfo(loc.timezone if loc else "America/Toronto")


def deliver(db: Session, s: ReportSchedule, now: datetime | None = None) -> int:
    """Build and queue one schedule's emails. Returns how many emails were queued."""
    now = now or utcnow()
    saved = db.get(SavedReport, s.saved_report_id)
    principal = load_principal(db, {"tid": str(s.tenant_id), "sub": str(s.created_by_employee_id or saved.employee_id),
                                    "scope": "admin"})
    ctx = Ctx(db, principal, None)
    q = query_of(saved)
    if saved.report != "daily_summary":
        q = replace(q, preset=SCHEDULE_PERIOD[s.frequency], start=None, end=None)
    r, data = build(ctx, saved.report, q)
    loc_ids = [x["id"] for x in data["locations"]]
    perms = [P.ANALYTICS_VIEW, *REPORT_PERMS.get(saved.report, [])]
    if len(loc_ids) > 1:
        perms.append(P.ANALYTICS_COMPARE)
    people = alerts.recipients(db, s.recipient_ids, perms, loc_ids)
    skipped = len(s.recipient_ids or []) - len(people)
    title = TITLES.get(saved.report, saved.report)
    per = data["period"]
    span = f"{per['start']}" if per["start"] == per["end"] else f"{per['start']} to {per['end']}"
    subject = f"{saved.name}: {title}, {span}"
    text = summary_text(data) if saved.report == "daily_summary" else _cards_text(data)
    body = (f"{saved.name} ({title})\nLocations: {', '.join(x['name'] for x in data['locations'])}\n"
            f"Business days: {span}\n\n{text}\n"
            "Costs and gross profit are operational estimates. Sent by Tablyx on a schedule; manage it under "
            "Analytics settings → Scheduled reports.")
    file = None
    if s.format in exports.FORMATS:
        fn, media = exports.FORMATS[s.format]
        file = (f"tablyx-{saved.report}-{per['start']}-to-{per['end']}.{s.format}", media.split(";")[0],
                fn(saved.report, title, data))
    first = loc_ids[0]
    for e in people:
        can_export = P.ANALYTICS_EXPORT in (e.role.permissions or [])
        alerts.queue_email(db, first, e.email, subject, body + ("" if not file or can_export else
                                                                "\n\n(The file is sent only to people allowed to "
                                                                "export reports.)"),
                           kind="scheduled_report", attachment=file if can_export else None)
    s.last_run_at = now
    s.last_error = (f"{skipped} recipient(s) skipped: inactive, no email address, or no access to this report"
                    if skipped else (None if people else "No recipients"))
    return len(people)


def _cards_text(data: dict) -> str:
    cards = data.get("cards") or data.get("totals") or []
    lines = []
    for c in cards:
        if c["value"] is None:
            continue
        s = f"  {c['label']}: {alerts.fmt(c['value'], c['unit'])}"
        if c.get("change_percent") is not None:
            s += f" ({c['change_percent']:+.1f}% vs comparison)"
        if c.get("target_status"):
            s += f", target {alerts.fmt(c['target'], c['unit'])} {c['target_status']}"
        lines.append(s)
    return "\n".join(lines) or "  (no figures)"


def run_due(db: Session, now: datetime | None = None) -> int:
    """Send every schedule that is due for the session's tenant. A failure is recorded on the schedule and the
    schedule moves on to its next time, so one bad report never blocks the others."""
    from app.modules.platform.entitlements import tenant_features

    if "advanced_analytics" not in tenant_features(db):  # scheduled reports are a plan feature
        return 0
    now = now or utcnow()
    sent = 0
    due = db.scalars(select(ReportSchedule).where(ReportSchedule.is_active.is_(True),
                                                  ReportSchedule.next_run_at <= now)
                     .order_by(ReportSchedule.next_run_at).limit(20).with_for_update(skip_locked=True)).all()
    for s in due:
        saved = db.get(SavedReport, s.saved_report_id)
        try:
            with db.begin_nested():
                sent += deliver(db, s, now)
        except Exception as e:  # noqa: BLE001 - recorded on the schedule
            log.warning("scheduled report %s failed: %s", s.id, e)
            s.last_run_at, s.last_error = now, f"{getattr(e, 'message', None) or e.__class__.__name__}"[:300]
        s.next_run_at = next_run(s, schedule_tz(db, saved), now)
    return sent


def count_due(db: Session, now: datetime) -> int:
    return db.scalar(select(func.count()).select_from(ReportSchedule).where(
        ReportSchedule.is_active.is_(True), ReportSchedule.next_run_at <= now)) or 0
