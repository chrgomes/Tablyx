"""Forecasts (Phase 7d): sales for the coming business days, the labour hours they call for, and the stock they will
use. Plain statistics calculated in the platform; no outside AI service. Advice only: a forecast never changes a
schedule, a price or a purchase order.

Method (documented in docs/phase7d-checklist.md):

* **Daily sales** for a business day = a recency-weighted average of net sales on the same weekday over the last
  8 weeks (weights 1, 0.8, 0.64, …). Each past value is first clipped to 50–150% of their median, so one holiday or
  one closed-early day does not swing the forecast. At least 3 past same weekdays are needed; otherwise there is
  no forecast for that day ("not enough history").
* **Range**: the forecast errors of the last 28 days' back-test (each day forecast from the days before it) give
  the 10th and 90th percentile; the range is the forecast × (1 + those errors). With fewer than 8 back-test days the
  range is ±30% and marked as rough.
* **Back-test**: the same method against "same day last week" over the last 28 days, as the average error (sum of
  |actual − forecast| ÷ sum of actual sales). The method is kept only if it beats that simple baseline; the page shows
  both numbers.
* **Hours of the day**: the share of the weekday's sales closed in each local hour, over the same 8 weeks.
* **Staffing**: forecast sales ÷ the sales-per-labour-hour target (or, without one, the last 28 days' actual).
* **Inventory demand**: each stock item's recipe usage per dollar of net sales over the last 28 days × forecast
  sales, against stock on hand, the reorder point and the supplier's lead time.
"""
import math
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from statistics import median

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.deps import Ctx, utcnow
from app.core.errors import Forbidden, NotFound
from app.core.permissions import P
from app.models import (
    Forecast,
    InventoryItem,
    InventoryStock,
    KpiMeasurement,
    Location,
    Order,
    Shift,
    StockMovement,
    Supplier,
)
from app.models.enums import MovementKind, OrderStatus
from app.modules.analytics import facts as F
from app.modules.analytics.business_day import Hours
from app.modules.analytics.operations import col, fig, table
from app.modules.analytics.targets import Layout

WEEKS = 8
DECAY = 0.8
MIN_SAME_WEEKDAY = 3
BACKTEST_DAYS = 28
HORIZON = 14
STORE_DAYS = 7
DEFAULT_SPREAD = 0.3
DEFAULT_LEAD_DAYS = 2
METHOD = "Same-weekday average, last 8 weeks, recent weeks weighted more"
METHOD_CODE = "same_weekday_8w_v1"  # stored with each forecast
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@dataclass
class History:
    """A location's net sales per open business day (0 when open without sales) since its first sale."""
    location: Location
    hours: Hours
    until: date  # exclusive
    days: dict[date, int] = field(default_factory=dict)
    hourly: dict[tuple[int, int], int] = field(default_factory=dict)  # (weekday, local hour) -> cents
    first_sale: date | None = None


def history(db: Session, loc: Location, until: date, weeks: int = WEEKS + 4) -> History:
    """Net sales by business day, the same definition as the Net sales KPI (refunds on the day they succeeded)."""
    h = Hours.of(loc)
    out = History(loc, h, until)
    start = until - timedelta(days=weeks * 7)
    s, e = h.bounds(start, until - timedelta(days=1))
    first = db.scalar(select(func.min(Order.closed_at)).where(Order.location_id == loc.id,
                                                              Order.status == OrderStatus.CLOSED))
    if first is None:
        return out
    out.first_sale = h.day_of(first)
    f = F.Facts()
    w = F.Window(loc, s, e)
    F._sales(db, w, F.Filters(), h, f)
    F._refunds(db, w, F.Filters(), h, f)
    for i in range((until - start).days):
        d = start + timedelta(days=i)
        if d >= out.first_sale and h.is_open_day(d):
            b = f.by_day.get(d.isoformat())
            out.days[d] = b.net if b else 0
    for closed_at, sub, disc in db.execute(select(Order.closed_at, Order.subtotal_cents, Order.discount_cents).where(
            Order.location_id == loc.id, Order.status == OrderStatus.CLOSED, Order.closed_at >= s,
            Order.closed_at < e)).all():
        key = (h.day_of(closed_at).weekday(), closed_at.astimezone(h.tz).hour)
        out.hourly[key] = out.hourly.get(key, 0) + sub - disc
    return out


def predict(days: dict[date, int], day: date, cutoff: date) -> tuple[float, int] | None:
    """The forecast for ``day`` from the days before ``cutoff``: (cents, how many past weekdays it used)."""
    past = []
    for i in range(1, WEEKS + 8):
        d = day - timedelta(days=7 * i)
        if d < cutoff and d in days:
            past.append(days[d])
        if len(past) == WEEKS:
            break
    if len(past) < MIN_SAME_WEEKDAY:
        return None
    med = median(past)
    clipped = [min(max(v, 0.5 * med), 1.5 * med) for v in past]
    weights = [DECAY ** i for i in range(len(clipped))]
    return sum(w * v for w, v in zip(weights, clipped, strict=True)) / sum(weights), len(past)


def _quantile(v: list[float], q: float) -> float:
    s = sorted(v)
    pos = q * (len(s) - 1)
    lo = math.floor(pos)
    return s[lo] + (s[min(lo + 1, len(s) - 1)] - s[lo]) * (pos - lo)


@dataclass
class Backtest:
    days: int
    error: float | None  # sum |a − f| / sum a, as a fraction
    naive_error: float | None
    bias: float | None  # sum (f − a) / sum a
    relative: list[float]  # (a − f) / f per day, for the range

    @property
    def beats_naive(self) -> bool | None:
        if self.error is None or self.naive_error is None:
            return None
        return self.error < self.naive_error

    def range(self) -> tuple[float, float, bool]:
        """(low factor, high factor, rough?)"""
        if len(self.relative) < 8:
            return 1 - DEFAULT_SPREAD, 1 + DEFAULT_SPREAD, True
        return max(0.0, 1 + _quantile(self.relative, 0.1)), 1 + _quantile(self.relative, 0.9), False


def backtest(hist: History, days: int = BACKTEST_DAYS) -> Backtest:
    rel, ae, ne, act, bias = [], 0.0, 0.0, 0.0, 0.0
    n = 0
    for i in range(days, 0, -1):
        d = hist.until - timedelta(days=i)
        if d not in hist.days:
            continue
        p = predict(hist.days, d, d)
        naive = hist.days.get(d - timedelta(days=7))
        if p is None or naive is None:
            continue
        a = hist.days[d]
        n += 1
        ae += abs(a - p[0])
        ne += abs(a - naive)
        act += a
        bias += p[0] - a
        if p[0] > 0:
            rel.append((a - p[0]) / p[0])
    if not n or act <= 0:
        return Backtest(n, None, None, None, rel)
    return Backtest(n, ae / act, ne / act, bias / act, rel)


def _profile(hist: History, weekday: int) -> dict[int, float]:
    cells = {hr: v for (wd, hr), v in hist.hourly.items() if wd == weekday and v > 0}
    if not cells:  # no sales on that weekday yet: all weekdays together
        cells = {}
        for (_wd, hr), v in hist.hourly.items():
            if v > 0:
                cells[hr] = cells.get(hr, 0) + v
    total = sum(cells.values())
    return {hr: v / total for hr, v in sorted(cells.items())} if total else {}


@dataclass
class DayForecast:
    day: date
    open: bool
    value: float | None
    low: float | None
    high: float | None
    weeks: int


def forecast_days(hist: History, start: date, n: int, bt: Backtest | None = None) -> list[DayForecast]:
    bt = bt or backtest(hist)
    lo, hi, _ = bt.range()
    out = []
    for i in range(n):
        d = start + timedelta(days=i)
        if not hist.hours.is_open_day(d):
            out.append(DayForecast(d, False, 0, 0, 0, 0))
            continue
        p = predict(hist.days, d, hist.until)
        if p is None:
            out.append(DayForecast(d, True, None, None, None, 0))
        else:
            out.append(DayForecast(d, True, p[0], p[0] * lo, p[0] * hi, p[1]))
    return out


# ---------- access ----------
def _location(ctx: Ctx, location_id: uuid.UUID) -> Location:
    ctx.principal.require(P.ANALYTICS_VIEW)
    ctx.principal.require_location(location_id)
    loc = ctx.db.get(Location, location_id)
    if loc is None:
        raise NotFound("Location not found")
    return loc


def _meta(loc: Location, today: date, now: datetime, days: int = 1) -> dict:
    """Also the fields the report exports read (locations, period, filters)."""
    return {"location": {"id": loc.id, "name": loc.name}, "today": today, "generated_at": now,
            "locations": [{"id": loc.id, "name": loc.name}],
            "period": {"preset": "forecast", "start": today, "end": today + timedelta(days=max(days, 1) - 1),
                       "days": days, "partial": False},
            "comparison": None, "filters": {"channels": [], "employee_id": None},
            "advice_only": "Forecasts are estimates from past sales. Nothing is changed automatically."}


def _c(v: float | None) -> int | None:
    return round(v) if v is not None else None


# ---------- sales forecast ----------
def sales(ctx: Ctx, location_id: uuid.UUID, days: int = HORIZON) -> dict:
    """The next ``days`` business days (today first), with ranges, the back-test and the accuracy of the stored
    day-ahead forecasts."""
    loc = _location(ctx, location_id)
    now = utcnow()
    h = Hours.of(loc)
    today = h.day_of(now)
    hist = history(ctx.db, loc, today)
    bt = backtest(hist)
    lo, hi, rough = bt.range()
    fc = forecast_days(hist, today, days, bt)
    open_days = [d for d in hist.days if d < today]
    enough = any(x.value is not None for x in fc)
    rows = []
    for x in fc:
        last_week = hist.days.get(x.day - timedelta(days=7))
        rows.append({"day": x.day, "weekday": WEEKDAY_NAMES[x.day.weekday()], "open": x.open,
                     "forecast_cents": _c(x.value), "low_cents": _c(x.low), "high_cents": _c(x.high),
                     "same_day_last_week_cents": last_week,
                     "basis": (f"{x.weeks} past {WEEKDAY_NAMES[x.day.weekday()]}s" if x.weeks
                               else ("Closed" if not x.open else "Not enough history"))})
    actual = [{"day": d, "net_cents": hist.days[d]} for d in sorted(hist.days) if d >= today - timedelta(days=28)]
    profiles = {WEEKDAY_NAMES[wd]: [{"hour": hr, "share_percent": round(s * 100, 1)}
                                    for hr, s in _profile(hist, wd).items()] for wd in range(7)}
    note = None
    if not enough:
        note = (f"Not enough history yet: forecasts need sales on at least {MIN_SAME_WEEKDAY} past weeks of the same "
                f"weekday ({len(open_days)} open days with data so far).")
    elif rough:
        note = "Ranges are rough (±30%) until there are 8 days of back-test history."
    week = [x for x in fc[:7] if x.value is not None]
    summary = [
        fig("Next 7 days forecast", _c(sum(x.value for x in week)) if week else None, "cents",
            f"Range {_money(sum(x.low for x in week))}–{_money(sum(x.high for x in week))}" if week else None,
            key="next_7_days"),
        fig("Forecast error (back-test)", _pct(bt.error), "percent",
            f"Last {bt.days} open days, each forecast from the days before it", key="error"),
        fig("Same day last week error", _pct(bt.naive_error), "percent", "The simple baseline the method must beat",
            key="naive_error"),
    ]
    acc = accuracy(ctx.db, loc, today)
    if acc["days"]:
        summary.append(fig("Day-ahead accuracy", acc["error_percent"], "percent",
                           f"Stored forecasts vs actual, {acc['days']} days; {acc['within_range_percent']}% inside "
                           "the range", key="day_ahead_error"))
    return {**_meta(loc, today, now, days), "method": METHOD, "enough_history": enough, "note": note,
            "history_days": len(open_days), "first_sale": hist.first_sale,
            "backtest": {"days": bt.days, "error_percent": _pct(bt.error), "naive_error_percent": _pct(bt.naive_error),
                         "bias_percent": _pct(bt.bias), "beats_naive": bt.beats_naive,
                         "range_low_percent": round((lo - 1) * 100, 1), "range_high_percent": round((hi - 1) * 100, 1),
                         "rough_range": rough},
            "accuracy": acc, "days": rows, "actual": actual, "profiles": profiles, "summary": summary,
            "tables": [table("forecast", "Sales forecast", [
                col("day", "Business day", "date"), col("weekday", "Weekday"),
                col("forecast_cents", "Forecast", "cents"), col("low_cents", "Low", "cents"),
                col("high_cents", "High", "cents"), col("same_day_last_week_cents", "Same day last week", "cents"),
                col("basis", "Based on")], rows, f"{METHOD}. Net sales, as on the KPI dashboard. Holidays and "
                                                  "local events are not known to the forecast. Estimates, not results.")]}


def _pct(v: float | None) -> float | None:
    return round(v * 100, 1) if v is not None else None


def _money(cents: float) -> str:
    return f"${cents / 100:,.0f}"


def accuracy(db: Session, loc: Location, today: date, days: int = 28) -> dict:
    """Stored day-ahead forecasts against the day's measured net sales."""
    rows = db.execute(select(Forecast.business_day, Forecast.value, Forecast.low, Forecast.high, KpiMeasurement.value)
                      .join(KpiMeasurement, (KpiMeasurement.location_id == Forecast.location_id)
                            & (KpiMeasurement.business_day == Forecast.business_day)
                            & (KpiMeasurement.kpi_key == "net_sales"))
                      .where(Forecast.location_id == loc.id, Forecast.kind == "net_sales",
                             Forecast.business_day >= today - timedelta(days=days), Forecast.business_day < today,
                             KpiMeasurement.value.is_not(None))
                      .order_by(Forecast.business_day)).all()
    act = sum(float(a) for *_, a in rows)
    err = sum(abs(float(a) - float(v)) for _, v, _, _, a in rows)
    inside = sum(1 for _, _, lo, hi, a in rows if lo <= a <= hi)
    return {"days": len(rows), "error_percent": round(err / act * 100, 1) if act > 0 else None,
            "within_range_percent": round(inside / len(rows) * 100) if rows else None,
            "rows": [{"day": d, "forecast_cents": _c(float(v)), "actual_cents": _c(float(a))}
                     for d, v, _, _, a in rows]}


def store(db: Session, loc: Location, made_on: date, now: datetime) -> int:
    """At a day close: the forecast for the next business days, overwriting earlier ones for days not yet begun."""
    hist = history(db, loc, made_on + timedelta(days=1))
    n = 0
    for x in forecast_days(hist, made_on + timedelta(days=1), STORE_DAYS):
        if x.value is None or not x.open:
            continue
        stmt = insert(Forecast).values(tenant_id=loc.tenant_id, location_id=loc.id, kind="net_sales",
                                       business_day=x.day, value=Decimal(round(x.value)), low=Decimal(round(x.low)),
                                       high=Decimal(round(x.high)), method=METHOD_CODE, made_on=made_on, made_at=now)
        db.execute(stmt.on_conflict_do_update(
            index_elements=["location_id", "kind", "business_day"],
            set_={"value": stmt.excluded.value, "low": stmt.excluded.low, "high": stmt.excluded.high,
                  "method": stmt.excluded.method, "made_on": stmt.excluded.made_on, "made_at": stmt.excluded.made_at}))
        n += 1
    return n


# ---------- staffing ----------
def _splh(db: Session, loc: Location, today: date) -> tuple[float | None, str]:
    t = Layout.load(db).targets
    target = t.get((loc.id, "sales_per_labour_hour"), t.get((None, "sales_per_labour_hour")))
    if target:
        return float(target), "your sales-per-labour-hour target"
    h = Hours.of(loc)
    s, e = h.bounds(today - timedelta(days=28), today - timedelta(days=1))
    f = F.Facts()
    w = F.Window(loc, s, e)
    F._sales(db, w, F.Filters(), h, f)
    F._refunds(db, w, F.Filters(), h, f)
    F._labour(db, w, F.Filters(), f)
    if f.labour_hours < 1 or f.net <= 0:
        return None, "no target and no clocked hours in the last 28 days"
    return f.net / f.labour_hours, "the last 28 days' actual sales per labour hour"


def staffing(ctx: Ctx, location_id: uuid.UUID, day: date | None = None) -> dict:
    """Forecast sales ÷ sales per labour hour, against the published schedule: per day for the next 7 days, and per
    hour for one day. Advice only; the schedule is never changed."""
    ctx.principal.require(P.ANALYTICS_LABOUR)
    loc = _location(ctx, location_id)
    db = ctx.db
    now = utcnow()
    h = Hours.of(loc)
    today = h.day_of(now)
    hist = history(db, loc, today)
    fc = forecast_days(hist, today, 7)
    splh, basis = _splh(db, loc, today)
    s, e = h.bounds(today, today + timedelta(days=6))
    shifts = db.scalars(select(Shift).where(Shift.location_id == loc.id, Shift.published.is_(True),
                                            Shift.starts_at < e, Shift.ends_at > s)).all()
    rows = []
    for x in fc:
        window = h.window(x.day)
        sched = 0.0
        if window:
            ds, de = h.day_start(x.day), h.day_start(x.day + timedelta(days=1))
            sched = sum((min(sh.ends_at, de) - max(sh.starts_at, ds)).total_seconds() / 3600 for sh in shifts
                        if sh.starts_at < de and sh.ends_at > ds)
        need = x.value / splh if (x.value is not None and splh) else None
        rows.append({"day": x.day, "weekday": WEEKDAY_NAMES[x.day.weekday()], "open": x.open,
                     "forecast_cents": _c(x.value), "suggested_hours": round(need, 1) if need is not None else None,
                     "scheduled_hours": round(sched, 1),
                     "difference_hours": round(sched - need, 1) if need is not None else None,
                     "advice": _staff_advice(x.open, need, sched, x.value is not None)})
    pick = day if day and today <= day < today + timedelta(days=7) else today
    hourly = []
    fx = next(x for x in fc if x.day == pick)
    window = h.window(pick)
    if window and fx.value is not None:
        prof = _profile(hist, pick.weekday())
        t = window[0].astimezone(h.tz).replace(minute=0, second=0, microsecond=0)
        while t < window[1]:
            hr = t.hour
            mid = t + timedelta(minutes=30)
            sales_h = fx.value * prof.get(hr, 0)
            on = sum(1 for sh in shifts if sh.starts_at <= mid < sh.ends_at)
            need = sales_h / splh if splh else None
            hourly.append({"hour": f"{hr:02d}:00", "forecast_cents": _c(sales_h),
                           "suggested_staff": round(need, 1) if need is not None else None, "scheduled_staff": on})
            t += timedelta(hours=1)
    return {**_meta(loc, today, now, 7), "sales_per_labour_hour_cents": _c(splh), "basis": basis, "day": pick,
            "days": rows, "hours": hourly,
            "summary": [fig("Sales per labour hour used", _c(splh), "cents", basis, key="splh"),
                        fig("Suggested hours, next 7 days",
                            round(sum(r["suggested_hours"] or 0 for r in rows), 1) if splh else None, "hours",
                            key="suggested_hours"),
                        fig("Scheduled hours, next 7 days", round(sum(r["scheduled_hours"] for r in rows), 1), "hours",
                            "Published shifts", key="scheduled_hours")],
            "tables": [table("staffing", "Staffing forecast", [
                col("day", "Business day", "date"), col("weekday", "Weekday"),
                col("forecast_cents", "Forecast sales", "cents"), col("suggested_hours", "Suggested hours", "hours"),
                col("scheduled_hours", "Scheduled hours", "hours"), col("difference_hours", "Difference", "hours"),
                col("advice", "Suggestion")], rows,
                "Suggested hours cover forecast sales only; add your minimum crew for opening, closing and prep. "
                "The schedule is never changed automatically."),
                table("hourly", f"By hour, {pick:%A %B %-d}", [
                    col("hour", "Hour"), col("forecast_cents", "Forecast sales", "cents"),
                    col("suggested_staff", "Suggested staff", "count"),
                    col("scheduled_staff", "Scheduled staff", "count")], hourly)]}


def _staff_advice(open_: bool, need: float | None, sched: float, forecast: bool = True) -> str:
    if not open_:
        return "Closed"
    if not forecast:
        return "No forecast yet"
    if need is None:
        return "Set a sales-per-labour-hour target under Analytics settings"
    if sched == 0:
        return "Nothing scheduled yet"
    diff = sched - need
    if diff > max(4, need * 0.25):
        return f"About {diff:.0f} h more than forecast sales need: review the schedule"
    if diff < -max(4, need * 0.25):
        return f"About {-diff:.0f} h short of what forecast sales need: review the schedule"
    return "In line with the forecast"


# ---------- inventory demand ----------
def inventory(ctx: Ctx, location_id: uuid.UUID, days: int = 7) -> dict:
    """Each stock item's forecast usage over the supplier's lead time plus ``days``, against stock on hand. Items that
    will run out or reach the reorder point first. Suggested order quantities only; no purchase order is created."""
    p = ctx.principal
    if not (p.has(P.ANALYTICS_FINANCIAL) or p.has(P.INVENTORY_MANAGE)):
        raise Forbidden("Needs analytics.financial or inventory.manage", code="permission_denied")
    loc = _location(ctx, location_id)
    db = ctx.db
    now = utcnow()
    h = Hours.of(loc)
    today = h.day_of(now)
    hist = history(db, loc, today)
    s, e = h.bounds(today - timedelta(days=28), today - timedelta(days=1))
    base_sales = sum(v for d, v in hist.days.items() if d >= today - timedelta(days=28))
    usage = dict(db.execute(select(StockMovement.item_id, -func.sum(StockMovement.quantity)).where(
        StockMovement.location_id == loc.id, StockMovement.kind.in_([MovementKind.SALE, MovementKind.SALE_RETURN]),
        StockMovement.created_at >= s, StockMovement.created_at < e).group_by(StockMovement.item_id)).all())
    fc = forecast_days(hist, today, 21)
    have_fc = all(x.value is not None for x in fc if x.open)
    open_28 = sum(1 for d in hist.days if d >= today - timedelta(days=28)) or 1
    show_cost = p.has(P.ANALYTICS_FINANCIAL)
    rows = []
    for st, it, lead in db.execute(select(InventoryStock, InventoryItem, Supplier.lead_days)
                                   .join(InventoryItem, InventoryItem.id == InventoryStock.item_id)
                                   .outerjoin(Supplier, Supplier.id == InventoryItem.default_supplier_id)
                                   .where(InventoryStock.location_id == loc.id, InventoryItem.is_active.is_(True))
                                   .order_by(InventoryItem.name)).all():
        used = float(usage.get(it.id) or 0)
        on_hand = float(st.on_hand)
        rp = float(st.reorder_point) if st.reorder_point is not None else None
        lead_days = lead if lead is not None else DEFAULT_LEAD_DAYS
        # per day: usage per dollar of sales × that day's forecast; without a forecast, the 28-day daily average
        daily = []
        for x in fc:
            if not x.open:
                daily.append(0.0)
            elif have_fc and base_sales > 0:
                daily.append(used / base_sales * (x.value or 0))
            else:
                daily.append(used / open_28)
        horizon = lead_days + days
        need = sum(daily[:horizon])
        runs_out = reorder_at = None
        left = on_hand
        for x, u in zip(fc, daily, strict=True):
            left -= u
            if reorder_at is None and rp is not None and left <= rp and u > 0:
                reorder_at = x.day
            if runs_out is None and left <= 0 and u > 0:
                runs_out = x.day
        per_day = sum(daily[:7]) / 7
        cover = round(on_hand / per_day, 1) if per_day > 0 else None
        suggest = max(0.0, need + (rp or 0) - on_hand)
        if used <= 0 and not (rp is not None and on_hand <= rp):
            continue
        by = today + timedelta(days=lead_days)
        status = ("Runs out before a delivery could arrive" if runs_out and runs_out <= by else
                  "Will run out" if runs_out else
                  "Reaches reorder point" if reorder_at else "Enough stock")
        row = {"item": it.name, "unit": it.unit.value, "on_hand": round(on_hand, 2),
               "used_28_days": round(used, 2), "forecast_usage": round(need, 2), "days_of_cover": cover,
               "runs_out": runs_out, "reorder_point_on": reorder_at, "lead_days": lead_days,
               "suggested_order": math.ceil(suggest * 100) / 100 if suggest > 0 else 0,
               "purchase_units": (math.ceil(suggest / float(it.units_per_purchase)) if suggest > 0 else 0),
               "purchase_unit": it.purchase_unit or it.unit.value, "status": status}
        if show_cost:
            row["order_cost_cents"] = round(suggest * float(it.cost_cents))
        rows.append(row)
    order = {"Runs out before a delivery could arrive": 0, "Will run out": 1, "Reaches reorder point": 2,
             "Enough stock": 3}
    rows.sort(key=lambda r: (order[r["status"]], r["days_of_cover"] if r["days_of_cover"] is not None else 1e9))
    cols = [col("item", "Item"), col("status", "Status"), col("unit", "Unit"), col("on_hand", "On hand", "count"),
            col("used_28_days", "Used, last 28 days", "count"),
            col("forecast_usage", "Forecast usage (lead time + days)", "count"),
            col("days_of_cover", "Days of cover", "count"), col("runs_out", "Runs out", "date"),
            col("reorder_point_on", "Reorder point on", "date"), col("lead_days", "Lead days", "count"),
            col("suggested_order", "Suggested order", "count"), col("purchase_units", "Purchase units", "count"),
            col("purchase_unit", "Purchase unit")]
    if show_cost:
        cols.append(col("order_cost_cents", "Order cost (estimate)", "cents"))
    urgent = sum(1 for r in rows if r["status"] != "Enough stock")
    note = None if have_fc else "Not enough sales history for a forecast: usage uses the last 28 days' daily average."
    return {**_meta(loc, today, now, days), "days": days, "note": note,
            "summary": [fig("Items needing an order", urgent, "count", key="needs_order"),
                        fig("Items with usage", sum(1 for r in rows if r["used_28_days"] > 0), "count",
                            "Recipe usage from sales, last 28 days", key="with_usage")]
            + ([fig("Suggested order cost", sum(r["order_cost_cents"] for r in rows), "cents",
                    "At average cost; an estimate", key="order_cost")] if show_cost else []),
            "tables": [table("demand", "Inventory demand forecast", cols, rows,
                             "Usage per dollar of sales × forecast sales, over the supplier's lead time "
                             f"(default {DEFAULT_LEAD_DAYS} days) plus {days} days, with the reorder point as safety "
                             "stock. Suggested quantities only; purchase orders are never created automatically.")]}
