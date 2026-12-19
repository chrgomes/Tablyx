"""Day close (Phase 7c): after a location's closing time (plus a grace period for late payments) the background
worker records the business day as closed, stores each KPI's value for it, and checks the day-close alert rules.
For the latest closed day it also looks for unusual results (Phase 7d ``insights``) and stores the forecast for the
coming days (``forecast.store``).
Once the next business day has begun the values are recomputed once more, quietly, so late corrections are kept
(``final``). Live alert rules are checked here too, every few minutes, against today so far.

Reports always read live data; the stored measurements feed alerts, the daily summary email and the trend API."""
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.deps import utcnow
from app.models import DayClose, KpiMeasurement, Location
from app.models.enums import AlertScope
from app.modules.analytics import alerts, forecast, insights, kpis
from app.modules.analytics.business_day import Hours
from app.modules.analytics.facts import Catalog, Facts, Window, collect

GRACE = timedelta(hours=2)  # after closing time, for late payments and closing duties
BACKFILL_DAYS = 56  # 8 weeks: the baseline for day-close insights (7d)
LIVE_EVERY = timedelta(minutes=5)
ALL_PERMS = frozenset(k.permission for k in kpis.KPIS.values() if k.permission)


def day_facts(db: Session, loc: Location, day: date, *, until: datetime | None = None,
              catalog: Catalog | None = None) -> Facts:
    h = Hours.of(loc)
    s, e = h.bounds(day, day)
    if until is not None:
        e = min(e, until)
    return collect(db, [Window(loc, s, e)], catalog=catalog, business_days=1 if h.is_open_day(day) else 0)


def values(f: Facts) -> dict[str, tuple[float | None, float | None]]:
    """Every tracked KPI: (value, completeness %)."""
    out = {}
    for c in kpis.cards(list(kpis.KPIS), f, None, ALL_PERMS):
        if c["tracked"]:
            out[c["key"]] = (c["value"], c["completeness_percent"])
    return out


def _store(db: Session, loc: Location, day: date, vals: dict, now: datetime) -> None:
    db.execute(delete(KpiMeasurement).where(KpiMeasurement.location_id == loc.id,
                                            KpiMeasurement.business_day == day))
    db.add_all([KpiMeasurement(location_id=loc.id, business_day=day, kpi_key=k, value=v, completeness=c,
                               computed_at=now) for k, (v, c) in vals.items()])


def close_location(db: Session, loc: Location, now: datetime, catalog: Catalog | None = None,
                   advanced: bool = True) -> int:
    """Close the location's finished business days. Returns how many days were closed (or finalised)."""
    h = Hours.of(loc)
    today = h.day_of(now)
    first = max(today - timedelta(days=BACKFILL_DAYS), h.day_of(loc.created_at))
    done = {d.business_day: d for d in db.scalars(select(DayClose).where(
        DayClose.location_id == loc.id, DayClose.business_day >= first, DayClose.business_day < today))}
    latest: tuple[date, dict] | None = None
    n = 0
    for i in range((today - first).days):
        day = first + timedelta(days=i)
        rec = done.get(day)
        if rec is not None and rec.final:
            continue
        window = h.window(day)
        if window is None:  # closed all day: nothing to measure
            if rec is None:
                db.add(DayClose(location_id=loc.id, business_day=day, closed_at=now, final=True))
                n += 1
            continue
        final = now >= h.day_start(day + timedelta(days=1))
        if rec is None and now < window[1] + GRACE:
            continue
        catalog = catalog or Catalog.load(db)
        vals = values(day_facts(db, loc, day, catalog=catalog))
        _store(db, loc, day, vals, now)
        if rec is None:
            db.add(DayClose(location_id=loc.id, business_day=day, closed_at=now, final=final))
            latest = (day, vals)
        else:
            rec.final, rec.closed_at = final, now
        n += 1
    # alerts look at the most recent day closed now (a backfill does not replay old breaches)
    if advanced and latest and latest[0] >= today - timedelta(days=2):  # alerts and insights: plan feature
        day, vals = latest
        for rule in alerts.rules_for(db, loc, AlertScope.DAY_CLOSE):
            alerts.evaluate(db, rule, loc, day, vals.get(rule.kpi_key, (None, None))[0], now)
        db.flush()
        insights.detect(db, loc, day, vals, now)  # 7d: unusual results against the location's usual days
        forecast.store(db, loc, day, now)  # 7d: the day-ahead forecast, to measure accuracy later
    return n


def check_live(db: Session, loc: Location, now: datetime, catalog: Catalog | None = None) -> int:
    """Live rules: today so far, while the location is open. Returns how many alerts fired."""
    h = Hours.of(loc)
    today = h.day_of(now)
    alerts.resolve_stale_live(db, loc, today, now)
    rules = [r for r in alerts.rules_for(db, loc, AlertScope.LIVE)
             if r.checked_at is None or now - r.checked_at >= LIVE_EVERY - timedelta(seconds=5)]
    window = h.window(today)
    if not rules or window is None or now < window[0]:
        return 0
    vals = values(day_facts(db, loc, today, until=now, catalog=catalog))
    fired = 0
    for rule in rules:
        fired += alerts.evaluate(db, rule, loc, today, vals.get(rule.kpi_key, (None, None))[0], now) is not None
    return fired


def run(db: Session, now: datetime | None = None) -> dict[str, int]:
    """One pass for the session's tenant: close finished days and check live rules at every active location."""
    from app.models import AlertRule

    now = now or utcnow()
    from app.modules.platform.entitlements import tenant_features

    catalog = Catalog.load(db)
    advanced = "advanced_analytics" in tenant_features(db)
    out = {"days_closed": 0, "live_alerts": 0}
    for loc in db.scalars(select(Location).where(Location.is_active.is_(True)).order_by(Location.name)):
        out["days_closed"] += close_location(db, loc, now, catalog, advanced=advanced)
        if advanced:
            out["live_alerts"] += check_live(db, loc, now, catalog)
    for rule in db.scalars(select(AlertRule).where(AlertRule.is_active.is_(True),
                                                   AlertRule.scope == AlertScope.LIVE)):
        if rule.checked_at is None or now - rule.checked_at >= LIVE_EVERY - timedelta(seconds=5):
            rule.checked_at = now
    return out
