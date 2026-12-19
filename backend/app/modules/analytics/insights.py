"""Business insights (Phase 7d): unusual results and patterns in a location's own data, each explained with the
figures behind it and a link to the report that shows them. Calculated in the platform with plain statistics; no
outside AI service. Insights are advice: nothing here changes a price, a schedule, a purchase order or a setting.

Two kinds:

* **Day-close anomalies** (stored in ``analytics_insights``): when the worker closes a business day, each watched KPI
  is compared with the location's previous 28 closed days (net sales: the same weekday over the last 8 weeks). A
  value is unusual when it is at least 3 robust standard deviations (1.4826 × the median absolute deviation) from the
  median and also differs by a meaningful minimum (e.g. 3 points of food cost). They appear on Today's "needs
  attention" list and in the daily summary email until acknowledged.
* **Patterns** (worked out live when the Insights page opens): sales trend, weekday pattern with a staffing hint,
  food and labour cost against the previous 28 days with what drove the change, waste, kitchen bottlenecks, unusual
  void, discount and refund patterns by employee, stock running low against the forecast, and menu suggestions.
"""
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import mean, median

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.deps import Ctx, utcnow
from app.core.errors import NotFound
from app.core.permissions import P
from app.models import (
    Employee,
    Insight,
    KitchenSettings,
    KitchenTicket,
    KitchenTicketItem,
    KpiMeasurement,
    Location,
    Order,
    OrderItem,
    Refund,
    StockMovement,
)
from app.models.enums import AlertSeverity, MovementKind, OrderItemStatus, OrderStatus, RefundState, TicketStatus
from app.modules.analytics import forecast, kpis
from app.modules.analytics.alerts import fmt
from app.modules.analytics.business_day import Hours
from app.modules.analytics.facts import Catalog, Window, collect
from app.modules.staff.service import emp_name


@dataclass(frozen=True)
class Watch:
    min_diff: float  # the smallest difference worth mentioning (points, minutes, or a fraction of the usual)
    relative: bool = False  # min_diff is a fraction of the usual value
    both: bool = False  # flag both directions (better is shown as information)


WATCHED: dict[str, Watch] = {
    "net_sales": Watch(0.25, relative=True, both=True),
    "food_cost_percent": Watch(3),
    "labour_cost_percent": Watch(5),
    "void_percent": Watch(2),
    "discount_percent": Watch(3),
    "refund_percent": Watch(2),
    "average_ticket_minutes": Watch(3),
    "order_accuracy": Watch(3),
    "waste": Watch(0.5, relative=True),
}
Z = 3.0
MIN_BASELINE = 7
MIN_SAME_WEEKDAY = 4
REPORT = "/admin/reports?tab="
DRILL = {"net_sales": REPORT + "sales", "food_cost_percent": REPORT + "financial",
         "labour_cost_percent": REPORT + "labour", "void_percent": REPORT + "front_of_house",
         "discount_percent": REPORT + "sales", "refund_percent": REPORT + "sales",
         "average_ticket_minutes": REPORT + "kitchen", "order_accuracy": REPORT + "kitchen",
         "waste": REPORT + "inventory"}


def robust(values: list[float]) -> tuple[float, float]:
    """(median, robust standard deviation)."""
    med = median(values)
    return med, 1.4826 * median([abs(v - med) for v in values])


def unusual(value: float, base: list[float], w: Watch) -> tuple[float, float, float] | None:
    """(median, difference, z) when ``value`` is unusual against ``base``, else None."""
    med, sd = robust(base)
    diff = value - med
    need = w.min_diff * abs(med) if w.relative else w.min_diff
    if abs(diff) < need or (w.relative and med == 0):
        return None
    if sd > 0 and abs(diff) < Z * sd:
        return None
    return med, diff, (abs(diff) / sd if sd > 0 else float("inf"))


# ---------- day-close anomalies ----------
def _baseline(db: Session, loc: Location, day: date) -> dict[str, dict[date, float]]:
    out: dict[str, dict[date, float]] = defaultdict(dict)
    for d, key, value in db.execute(select(KpiMeasurement.business_day, KpiMeasurement.kpi_key, KpiMeasurement.value)
                                    .where(KpiMeasurement.location_id == loc.id,
                                           KpiMeasurement.business_day >= day - timedelta(days=56),
                                           KpiMeasurement.business_day < day,
                                           KpiMeasurement.value.is_not(None))).all():
        out[key][d] = float(value)
    return out


def _usual(key: str, series: dict[date, float], day: date) -> list[float]:
    if key == "net_sales":
        vals = [series[d] for d in series if (day - d).days % 7 == 0]
        return vals if len(vals) >= MIN_SAME_WEEKDAY else []
    vals = [v for d, v in series.items() if d >= day - timedelta(days=28)]
    return vals if len(vals) >= MIN_BASELINE else []


def _ratio(series: dict[str, dict[date, float]], num: str, den: str, days: list[date]) -> float | None:
    vals = [series[num][d] / series[den][d] * 100 for d in days if series[den].get(d) and d in series[num]]
    return median(vals) if vals else None


def _drivers(key: str, vals: dict, base: dict[str, dict[date, float]], day: date) -> str:
    """What moved with the KPI, compared with the same usual days."""
    def v(k: str) -> float | None:
        return (vals.get(k) or (None, None))[0]

    if key == "labour_cost_percent":
        hrs, usual_h = v("labour_hours"), median(list(base["labour_hours"].values()) or [0])
        net, usual_n = v("net_sales"), median(list(base["net_sales"].values()) or [0])
        if hrs is not None and net is not None:
            return (f" Labour hours were {hrs:.1f} (usually {usual_h:.1f}) while net sales were {fmt(net, 'cents')} "
                    f"(usually {fmt(usual_n, 'cents')}).")
        return ""
    if key == "net_sales":
        t, a = v("transactions"), v("average_transaction")
        same = [d for d in base.get("transactions", {}) if (day - d).days % 7 == 0]
        if t is not None and same:
            ut = median([base["transactions"][d] for d in same])
            ua = median([base["average_transaction"][d] for d in same if d in base["average_transaction"]] or [0])
            return (f" Transactions: {t:.0f} (usually {ut:.0f}); average transaction {fmt(a, 'cents')} "
                    f"(usually {fmt(ua, 'cents')}).")
    return ""


def detect(db: Session, loc: Location, day: date, vals: dict[str, tuple[float | None, float | None]],
           now: datetime) -> list[Insight]:
    """Store the day's unusual KPIs (once per location, day and KPI). Called by the day close."""
    base = _baseline(db, loc, day)
    out = []
    for key, w in WATCHED.items():
        value = (vals.get(key) or (None, None))[0]
        if value is None:
            continue
        usual = _usual(key, base.get(key, {}), day)
        if not usual:
            continue
        hit = unusual(float(value), usual, w)
        if hit is None:
            continue
        med, diff, z = hit
        k = kpis.KPIS[key]
        worse = (diff > 0) == (k.better == "down")
        if not worse and not w.both:
            continue
        unit = k.unit
        delta = (f"{diff / med * 100:+.0f}%" if w.relative else
                 f"{diff:+.1f} points" if unit == "percent" else f"{diff:+.1f} min" if unit == "minutes" else "")
        span = "the same weekday over the last 8 weeks" if key == "net_sales" else "the previous 28 closed days"
        title = (f"{k.label} {'unusually high' if diff > 0 else 'unusually low'} on {day:%a %b %-d}: "
                 f"{fmt(value, unit)}")
        detail = (f"{k.label} was {fmt(value, unit)} against a usual {fmt(med, unit)} ({delta}), the median of "
                  f"{len(usual)} days ({span}; range {fmt(min(usual), unit)} to {fmt(max(usual), unit)})."
                  + _drivers(key, vals, base, day))
        sev = AlertSeverity.INFO if not worse else (AlertSeverity.CRITICAL if z >= 6 and abs(diff) >= 2 * (
            w.min_diff * abs(med) if w.relative else w.min_diff) else AlertSeverity.WARNING)
        evidence = {"value": float(value), "usual": med, "difference": diff, "days": len(usual),
                    "low": min(usual), "high": max(usual), "unit": unit,
                    "z": None if z == float("inf") else round(z, 1)}
        stmt = insert(Insight).values(tenant_id=loc.tenant_id, location_id=loc.id, business_day=day,
                                      kind="kpi_anomaly", subject=key, severity=sev, title=title[:200],
                                      detail=detail[:1000], evidence=evidence, permission=k.permission,
                                      drill=DRILL.get(key), created_at=now)
        db.execute(stmt.on_conflict_do_nothing(constraint="uq_analytics_insights_day"))
        out.append(key)
    return out


def stored(db: Session, location_ids: list[uuid.UUID], perms: frozenset[str], *, since: date | None = None,
           open_only: bool = False, limit: int = 50) -> list[Insight]:
    q = select(Insight).where(Insight.location_id.in_(location_ids))
    if since:
        q = q.where(Insight.business_day >= since)
    if open_only:
        q = q.where(Insight.acknowledged_at.is_(None))
    rows = db.scalars(q.order_by(Insight.business_day.desc(), Insight.created_at.desc()).limit(limit)).all()
    return [i for i in rows if i.permission is None or i.permission in perms]


def as_dict(i: Insight, names: dict[uuid.UUID, str] | None = None) -> dict:
    return {"id": i.id, "kind": i.kind, "subject": i.subject, "severity": i.severity.value, "title": i.title,
            "detail": i.detail, "evidence": i.evidence, "drill": i.drill, "business_day": i.business_day,
            "location_id": i.location_id, "location": (names or {}).get(i.location_id),
            "created_at": i.created_at, "acknowledged_at": i.acknowledged_at,
            "acknowledged_by": i.acknowledged_by_employee_id, "stored": True}


def acknowledge(ctx: Ctx, insight_id: uuid.UUID) -> Insight:
    i = ctx.db.get(Insight, insight_id)
    if i is None or (i.permission and not ctx.principal.has(i.permission)):
        raise NotFound("Insight not found")
    ctx.principal.require_location(i.location_id)
    if i.acknowledged_at is None:
        i.acknowledged_at = utcnow()
        i.acknowledged_by_employee_id = ctx.principal.employee_id
    return i


# ---------- live patterns ----------
def _item(kind: str, severity: str, title: str, detail: str, *, evidence: list[dict] | None = None,
          drill: str | None = None, permission: str | None = None) -> dict:
    return {"id": None, "kind": kind, "severity": severity, "title": title, "detail": detail,
            "evidence": evidence or [], "drill": drill, "permission": permission, "stored": False}


def _ev(label: str, value, unit: str) -> dict:  # noqa: ANN001
    return {"label": label, "value": value, "unit": unit}


def live(ctx: Ctx, location_id: uuid.UUID) -> dict:
    """Every pattern the caller may see for one location, most important first, with the open day-close anomalies
    of the last 14 days."""
    loc = forecast._location(ctx, location_id)
    p = ctx.principal
    db = ctx.db
    now = utcnow()
    h = Hours.of(loc)
    today = h.day_of(now)
    hist = forecast.history(db, loc, today)
    out: list[dict] = []
    checks = [lambda: _trend(hist, today), lambda: _weekday(hist, today), lambda: _kitchen(db, loc, h, today)]
    if p.has(P.ANALYTICS_FINANCIAL):
        checks += [lambda: _costs(db, loc, h, today), lambda: _waste(db, loc, h, today)]
    if p.has(P.ANALYTICS_LABOUR):
        checks.append(lambda: _people(db, loc, h, today))
    if p.has(P.ANALYTICS_FINANCIAL) or p.has(P.INVENTORY_MANAGE):
        checks.append(lambda: _stock(ctx, loc))
    if p.has(P.ANALYTICS_FINANCIAL):
        checks.append(lambda: _menu(ctx, loc))
    for c in checks:
        out.extend(c())
    rank = {"critical": 0, "warning": 1, "info": 2}
    out.sort(key=lambda i: rank[i["severity"]])
    anomalies = [as_dict(i, {loc.id: loc.name}) for i in
                 stored(db, [loc.id], p.permissions, since=today - timedelta(days=14))]
    return {**forecast._meta(loc, today, now), "summary": _daily(db, loc, today), "anomalies": anomalies,
            "insights": out,
            "method": "Patterns compare the last 28 days with the 28 before (kitchen and staff: the last 14 days) and "
                      "each employee or item with their peers. Calculated from this location's own data; "
                      "suggestions are never applied automatically."}


def _daily(db: Session, loc: Location, today: date) -> dict | None:
    """Yesterday's closed figures against the same weekday last week, in words."""
    rows = {(d, k): float(v) for d, k, v in db.execute(select(
        KpiMeasurement.business_day, KpiMeasurement.kpi_key, KpiMeasurement.value).where(
        KpiMeasurement.location_id == loc.id, KpiMeasurement.business_day.in_(
            [today - timedelta(days=1), today - timedelta(days=8)]), KpiMeasurement.value.is_not(None))).all()}
    day, prev = today - timedelta(days=1), today - timedelta(days=8)
    if (day, "net_sales") not in rows:
        return None
    parts = []
    for key in ("net_sales", "transactions", "average_transaction", "food_cost_percent", "labour_cost_percent",
                "average_ticket_minutes"):
        if (day, key) not in rows:
            continue
        k = kpis.KPIS[key]
        s = f"{k.label} {fmt(rows[(day, key)], k.unit)}"
        if (prev, key) in rows:
            a, b = rows[(day, key)], rows[(prev, key)]
            s += (f" ({(a - b) / b * 100:+.0f}%)" if k.unit in ("cents", "count") and b else
                  f" ({a - b:+.1f} pts)" if k.unit == "percent" else "")
        parts.append((s, k.permission))
    return {"business_day": day, "parts": [{"text": s, "permission": perm} for s, perm in parts],
            "note": "Closed figures for the last business day; changes are against the same weekday a week before."}


def _trend(hist: forecast.History, today: date) -> list[dict]:
    a = [v for d, v in hist.days.items() if today - timedelta(days=28) <= d < today]
    b = [v for d, v in hist.days.items() if today - timedelta(days=56) <= d < today - timedelta(days=28)]
    if len(a) < 14 or len(b) < 14 or not hist.first_sale or hist.first_sale > today - timedelta(days=56):
        return []
    ma, mb = mean(a), mean(b)
    if mb <= 0:
        return []
    ch = (ma - mb) / mb * 100
    if abs(ch) < 10:
        return []
    return [_item("sales_trend", "info" if ch > 0 else "warning",
                  f"Sales {'up' if ch > 0 else 'down'} {abs(ch):.0f}% over the last 4 weeks",
                  f"Average net sales per open day were {fmt(ma, 'cents')} over the last 28 days against "
                  f"{fmt(mb, 'cents')} over the 28 days before ({len(a)} and {len(b)} open days).",
                  evidence=[_ev("Last 28 days, per open day", round(ma), "cents"),
                            _ev("Previous 28 days, per open day", round(mb), "cents"),
                            _ev("Change", round(ch, 1), "percent")], drill=REPORT + "sales")]


DAYPARTS = [("lunch", 11, 15), ("afternoon", 15, 17), ("evening", 17, 22), ("late evening", 22, 29)]


def _weekday(hist: forecast.History, today: date) -> list[dict]:
    days = {d: v for d, v in hist.days.items() if d >= today - timedelta(days=56)}
    by_wd: dict[int, list[int]] = defaultdict(list)
    for d, v in days.items():
        by_wd[d.weekday()].append(v)
    avg = {wd: mean(v) for wd, v in by_wd.items() if len(v) >= 4}
    if len(avg) < 3:
        return []
    best = max(avg, key=avg.get)
    others = mean([v for wd, v in avg.items() if wd != best])
    if others <= 0 or avg[best] < 1.25 * others:
        return []
    # consistent: the weekday beat the rest of its own week in most weeks
    weeks = defaultdict(dict)
    for d, v in days.items():
        weeks[(d - timedelta(days=d.weekday())).isoformat()][d.weekday()] = v
    wins = total = 0
    for w in weeks.values():
        if best in w and len(w) >= 3:
            total += 1
            wins += w[best] > mean([v for wd, v in w.items() if wd != best])
    if total < 4 or wins / total < 0.75:
        return []
    name = forecast.WEEKDAY_NAMES[best]
    part = ""
    hourly = {hr: v for (wd, hr), v in hist.hourly.items() if wd == best}
    tot = sum(hourly.values())
    if tot > 0:
        shares = {label: sum(v for hr, v in hourly.items() if a <= (hr if hr >= 5 else hr + 24) < b) / tot
                  for label, a, b in DAYPARTS}
        top = max(shares, key=shares.get)
        part = f" {shares[top] * 100:.0f}% of {name} sales close in the {top}."
    return [_item("weekday_pattern", "info", f"{name} sales are consistently higher than other days",
                  f"{name}s averaged {fmt(avg[best], 'cents')} in net sales over the last 8 weeks against "
                  f"{fmt(others, 'cents')} for the other open days, and beat the rest of their week in {wins} of "
                  f"{total} weeks.{part} Consider reviewing staffing levels for this period.",
                  evidence=[_ev(f"{name} average", round(avg[best]), "cents"),
                            _ev("Other days average", round(others), "cents")],
                  drill="/admin/insights?tab=staffing")]


def _kitchen(db: Session, loc: Location, h: Hours, today: date) -> list[dict]:
    s, e = h.bounds(today - timedelta(days=14), today - timedelta(days=1))
    la = db.scalar(select(KitchenSettings.late_after_minutes).where(KitchenSettings.location_id == loc.id)) or 12
    tickets = {tid: (station, fired, (done - fired).total_seconds() > la * 60) for tid, station, fired, done in
               db.execute(select(KitchenTicket.id, KitchenTicket.station_name, KitchenTicket.fired_at,
                                 KitchenTicket.done_at).where(
                   KitchenTicket.location_id == loc.id, KitchenTicket.status == TicketStatus.DONE,
                   KitchenTicket.done_at.is_not(None), KitchenTicket.fired_at >= s, KitchenTicket.fired_at < e)).all()}
    late_ids = {t for t, (_, _, late) in tickets.items() if late}
    if len(tickets) < 20 or not late_ids:
        return []
    overall = len(late_ids) / len(tickets)
    on: dict[str, set] = defaultdict(set)
    for tid, name in db.execute(select(KitchenTicketItem.ticket_id, KitchenTicketItem.name).where(
            KitchenTicketItem.ticket_id.in_(list(tickets)), KitchenTicketItem.voided_at.is_(None))).all():
        on[name].add(tid)
    slow = []
    for name, ids in on.items():
        late = len(ids & late_ids)
        if len(ids) >= 5 and late >= 3 and late / len(ids) >= max(2 * overall, overall + 0.15):
            slow.append((late, name, len(ids)))
    out = []
    if slow:
        slow.sort(reverse=True)
        top = slow[:3]
        covered = set().union(*(on[n] for _, n, _ in top)) & late_ids
        share = len(covered) / len(late_ids) * 100
        names = ", ".join(f"{n} (late on {lt} of {t} tickets)" for lt, n, t in top)
        word = {1: "One menu item", 2: "Two menu items", 3: "Three menu items"}[len(top)]
        out.append(_item("kitchen_bottleneck", "warning",
                         f"{word} account for a disproportionate share of kitchen delays",
                         f"Over the last 14 days {len(late_ids)} of {len(tickets)} kitchen tickets ({overall:.0%}) "
                         f"took longer than {la} minutes. Tickets with {names} were late far more often; together "
                         f"they were on {share:.0f}% of the late tickets. Review their preparation, station load or "
                         "par levels.",
                         evidence=[_ev("Late tickets", len(late_ids), "count"),
                                   _ev("Share on these items", round(share, 1), "percent")],
                         drill=REPORT + "kitchen"))
    cells: dict[tuple[str, int], list[bool]] = defaultdict(list)
    for station, fired, late in tickets.values():
        cells[(station, fired.astimezone(h.tz).hour)].append(late)
    worst = sorted(((sum(v) / len(v), st, hr, len(v)) for (st, hr), v in cells.items()
                    if len(v) >= 8 and sum(v) / len(v) >= max(0.4, 2 * overall)), reverse=True)[:2]
    for rate, st, hr, n in worst:
        out.append(_item("kitchen_bottleneck", "warning", f"{st} falls behind around {hr:02d}:00",
                         f"{rate:.0%} of {n} {st} tickets fired between {hr:02d}:00 and {hr + 1:02d}:00 over the last "
                         f"14 days were late (over {la} minutes), against {overall:.0%} for the whole kitchen. "
                         "Consider more help on that station at that hour or prepping ahead.",
                         evidence=[_ev("Late in that hour", round(rate * 100, 1), "percent"),
                                   _ev("Kitchen overall", round(overall * 100, 1), "percent")],
                         drill=REPORT + "kitchen"))
    return out


def _costs(db: Session, loc: Location, h: Hours, today: date) -> list[dict]:
    cat = Catalog.load(db)

    def facts(a: int, b: int):  # noqa: ANN202
        s, e = h.bounds(today - timedelta(days=a), today - timedelta(days=b))
        days = sum(1 for i in range(a - b + 1) if h.is_open_day(today - timedelta(days=a - i)))
        return collect(db, [Window(loc, s, e)], catalog=cat, business_days=days)

    cur, prev = facts(28, 1), facts(56, 29)
    if cur.net <= 0 or prev.net <= 0:
        return []
    out = []
    fc_now, fc_prev = cur.cogs_cents / cur.net * 100, prev.cogs_cents / prev.net * 100
    if (cur.usage_cents or prev.usage_cents) and abs(fc_now - fc_prev) >= 2:
        parts = _cost_parts(cur, prev)
        up = fc_now > fc_prev
        main = [label for d, label in parts if (d > 0) == up and abs(d) >= 0.5][:2]
        why = (" The " + ("increase" if up else "decrease") + " is primarily associated with "
               + " and ".join(main) + ".") if main else ""
        out.append(_item("food_cost", "warning" if up else "info",
                         f"Food cost {'increased' if up else 'decreased'} compared with the previous 28 days",
                         f"Cost of goods (recipe usage, waste and count differences) was {fc_now:.1f}% of net sales "
                         f"over the last 28 days against {fc_prev:.1f}% over the 28 days before.{why} These are "
                         "operational estimates at average cost.",
                         evidence=[_ev("Last 28 days", round(fc_now, 1), "percent"),
                                   _ev("Previous 28 days", round(fc_prev, 1), "percent")]
                         + [_ev(label.capitalize(), round(d, 1), "points") for d, label in parts],
                         drill=REPORT + "inventory", permission=P.ANALYTICS_FINANCIAL))
    lc_now, lc_prev = kpis.KPIS["labour_cost_percent"].value(cur), kpis.KPIS["labour_cost_percent"].value(prev)
    if lc_now is not None and lc_prev is not None and abs(lc_now - lc_prev) >= 3:
        up = lc_now > lc_prev
        hrs = (cur.labour_hours - prev.labour_hours) / prev.labour_hours * 100 if prev.labour_hours else None
        net = (cur.net - prev.net) / prev.net * 100
        why = (f" Labour hours changed {hrs:+.0f}% while net sales changed {net:+.0f}%." if hrs is not None else "")
        out.append(_item("labour_cost", "warning" if up else "info",
                         f"Labour cost {'increased' if up else 'decreased'} compared with the previous 28 days",
                         f"Labour cost was {lc_now:.1f}% of net sales over the last 28 days against {lc_prev:.1f}% "
                         f"over the 28 days before.{why}",
                         evidence=[_ev("Last 28 days", round(lc_now, 1), "percent"),
                                   _ev("Previous 28 days", round(lc_prev, 1), "percent")],
                         drill=REPORT + "labour", permission=P.ANALYTICS_FINANCIAL))
    return out


def _cost_parts(cur, prev) -> list[tuple[float, str]]:  # noqa: ANN001
    """Change in points of net sales of each part of the cost of goods."""
    def parts(f) -> dict[str, float]:  # noqa: ANN001
        theo = f.usage_cents
        waste = f.waste_cents
        other = f.cogs_cents - theo - waste
        return {"higher ingredient consumption": theo / f.net * 100, "waste": waste / f.net * 100,
                "inventory variance": other / f.net * 100}

    a, b = parts(cur), parts(prev)
    out = [(a[k] - b[k], k) for k in a]
    out.sort(key=lambda x: -abs(x[0]))
    return out


def _waste(db: Session, loc: Location, h: Hours, today: date) -> list[dict]:
    def by_item(a: int, b: int) -> dict[str, int]:
        s, e = h.bounds(today - timedelta(days=a), today - timedelta(days=b))
        from app.models import InventoryItem
        return {name: -int(v) for name, v in db.execute(select(InventoryItem.name, func.sum(StockMovement.value_cents))
                                                        .join(InventoryItem, InventoryItem.id == StockMovement.item_id)
                                                        .where(StockMovement.location_id == loc.id,
                                                               StockMovement.kind == MovementKind.WASTE,
                                                               StockMovement.created_at >= s,
                                                               StockMovement.created_at < e)
                                                        .group_by(InventoryItem.name)).all()}

    cur, prev = by_item(28, 1), by_item(56, 29)
    tc, tp = sum(cur.values()), sum(prev.values())
    if tc < 5000:
        return []
    top = sorted(cur.items(), key=lambda x: -x[1])[:3]
    share = sum(v for _, v in top) / tc * 100
    up = tp > 0 and (tc - tp) / tp >= 0.25
    if not up and share < 60:
        return []
    names = ", ".join(f"{n} ({fmt(v, 'cents')})" for n, v in top)
    lead = (f"Waste was {fmt(tc, 'cents')} over the last 28 days, up {(tc - tp) / tp * 100:.0f}% from "
            f"{fmt(tp, 'cents')}." if up else f"Waste was {fmt(tc, 'cents')} over the last 28 days.")
    return [_item("waste", "warning" if up else "info",
                  "Waste is rising" if up else "A few items make up most of the waste",
                  f"{lead} {names} account for {share:.0f}% of it. Review prep quantities, storage and par levels "
                  "for these items.",
                  evidence=[_ev("Waste, last 28 days", tc, "cents"), _ev("Previous 28 days", tp, "cents")],
                  drill=REPORT + "inventory", permission=P.ANALYTICS_FINANCIAL)]


PATTERNS = {"voids": ("Voided items", 2.0), "discounts": ("Discounts", 3.0), "refunds": ("Refunds", 2.0)}


def _people(db: Session, loc: Location, h: Hours, today: date) -> list[dict]:
    """Voids, discounts and refunds per employee as a share of the sales they served, against their peers."""
    s, e = h.bounds(today - timedelta(days=14), today - timedelta(days=1))
    gross: dict[uuid.UUID, int] = dict(db.execute(select(Order.server_employee_id, func.sum(Order.subtotal_cents))
                                                  .where(Order.location_id == loc.id,
                                                         Order.status == OrderStatus.CLOSED,
                                                         Order.closed_at >= s, Order.closed_at < e,
                                                         Order.server_employee_id.is_not(None))
                                                  .group_by(Order.server_employee_id)).all())
    peers = {k: int(v) for k, v in gross.items() if v and v >= 50000}
    if len(peers) < 3:
        return []
    events: dict[str, dict[uuid.UUID, tuple[int, int]]] = {
        "voids": {k: (int(n), int(c)) for k, n, c in db.execute(
            select(OrderItem.voided_by_employee_id, func.count(), func.sum(OrderItem.line_total_cents))
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.location_id == loc.id, OrderItem.status == OrderItemStatus.VOIDED,
                   OrderItem.sent_at.is_not(None), OrderItem.voided_at >= s, OrderItem.voided_at < e)
            .group_by(OrderItem.voided_by_employee_id)).all() if k},
        "discounts": {k: (int(n), int(c)) for k, n, c in db.execute(
            select(Order.server_employee_id, func.count(), func.sum(Order.discount_cents))
            .where(Order.location_id == loc.id, Order.status == OrderStatus.CLOSED, Order.closed_at >= s,
                   Order.closed_at < e, Order.discount_cents > 0, Order.loyalty_reward.is_(False))
            .group_by(Order.server_employee_id)).all() if k},
        "refunds": {k: (int(n), int(c)) for k, n, c in db.execute(
            select(Refund.employee_id, func.count(), func.sum(Refund.amount_cents))
            .join(Order, Order.id == Refund.order_id)
            .where(Order.location_id == loc.id, Refund.state == RefundState.SUCCEEDED, Refund.succeeded_at >= s,
                   Refund.succeeded_at < e).group_by(Refund.employee_id)).all() if k},
    }
    names = {x.id: emp_name(x) for x in db.scalars(select(Employee).where(Employee.id.in_(list(peers))))}
    out = []
    for kind, by in events.items():
        label, min_pts = PATTERNS[kind]
        rates = {k: by.get(k, (0, 0))[1] / g * 100 for k, g in peers.items()}
        for emp, rate in sorted(rates.items(), key=lambda x: -x[1]):
            n, cents = by.get(emp, (0, 0))
            others = [r for k, r in rates.items() if k != emp]
            med = median(others)
            if n < 3 or rate < max(2 * med, med + min_pts):
                continue
            out.append(_item("transaction_pattern", "warning",
                             f"{label} by {names.get(emp, 'an employee')} are well above their peers",
                             f"Over the last 14 days {names.get(emp, 'this employee')} recorded {n} "
                             f"{label.lower()} worth {fmt(cents, 'cents')}, {rate:.1f}% of the "
                             f"{fmt(peers[emp], 'cents')} in sales they served, against a median of {med:.1f}% for "
                             f"{len(others)} colleagues. This is a pattern to review, not a finding of wrongdoing: "
                             "check the orders and the reasons given.",
                             evidence=[_ev("Their rate", round(rate, 1), "percent"),
                                       _ev("Colleagues' median", round(med, 1), "percent"), _ev("Count", n, "count")],
                             drill="/admin/orders", permission=P.ANALYTICS_LABOUR))
    return out


def _stock(ctx: Ctx, loc: Location) -> list[dict]:
    rows = forecast.inventory(ctx, loc.id)["tables"][0]["rows"]
    urgent = [r for r in rows if r["status"] != "Enough stock"]
    if not urgent:
        return []
    soon = [r for r in urgent if r["status"].startswith("Runs out before")]
    names = ", ".join(r["item"] for r in urgent[:5]) + ("…" if len(urgent) > 5 else "")
    return [_item("low_stock", "critical" if soon else "warning",
                  "Several inventory items are approaching their configured minimum stock levels"
                  if len(urgent) > 1 else f"{urgent[0]['item']} is approaching its minimum stock level",
                  f"At forecast usage, {len(urgent)} item{'s' if len(urgent) != 1 else ''} will reach the reorder "
                  f"point or run out within the next weeks: {names}."
                  + (f" {len(soon)} could run out before a delivery arrives." if soon else "")
                  + " Suggested quantities are on the inventory demand forecast; no order is placed automatically.",
                  evidence=[_ev("Items", len(urgent), "count"), _ev("Before a delivery", len(soon), "count")],
                  drill="/admin/insights?tab=inventory")]


def _menu(ctx: Ctx, loc: Location) -> list[dict]:
    from app.modules.analytics import operations, service

    r = service.run(ctx, service.Query(location_ids=(loc.id,), preset="last_30_days", compare="none"))
    rows = operations.menu(ctx, r)["tables"][0]["rows"]
    plow = [i for i in rows if i["quadrant"] == "Plowhorse" and i["quantity"] >= 10]
    dogs = [i for i in rows if i["quadrant"] == "Dog" and i["quantity"] >= 1]
    out = []
    if plow:
        top = sorted(plow, key=lambda i: -i["quantity"])[:3]
        out.append(_item("menu", "info", "Popular items with below-average margins",
                         "Over the last 30 days " + ", ".join(
                             f"{i['item']} ({i['quantity']} sold, {fmt(i['unit_margin_cents'], 'cents')} margin each, "
                             f"cost {i['food_cost_percent']}%)" for i in top)
                         + " sold well but earned less per item than their category's average. Review their price "
                           "or portion cost. Prices are never changed automatically.",
                         evidence=[_ev("Items", len(plow), "count")], drill=REPORT + "menu",
                         permission=P.ANALYTICS_FINANCIAL))
    if len(dogs) >= 2:
        names = ", ".join(i["item"] for i in sorted(dogs, key=lambda i: i["margin_cents"])[:4])
        out.append(_item("menu", "info", f"{len(dogs)} items sell slowly and earn below-average margins",
                         f"Over the last 30 days {names} were both less popular and less profitable than their "
                         "category's average. Consider reworking or replacing them.",
                         evidence=[_ev("Items", len(dogs), "count")], drill=REPORT + "menu",
                         permission=P.ANALYTICS_FINANCIAL))
    return out
