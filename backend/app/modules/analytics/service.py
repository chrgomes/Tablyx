"""Reports built from the KPI engine (Phase 7): resolve who may see which locations, turn a period into each
location's business-day window, collect the facts and shape them for the dashboard, report tables and exports."""
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.core.deps import Ctx, utcnow
from app.core.errors import AppError, Forbidden, NotFound
from app.core.permissions import P
from app.models import Employee, Location
from app.models.enums import OrderChannel, SalesClass
from app.modules.analytics import kpis
from app.modules.analytics.business_day import Hours, Period, comparison, period
from app.modules.analytics.facts import Bucket, Catalog, Facts, Filters, Window, collect
from app.modules.analytics.targets import Layout

CHANNEL_LABELS = {"dine_in": "Dine-in", "takeout": "Takeout", "delivery": "Delivery", "online": "Online ordering",
                  "qr": "QR table ordering", "catering": "Catering"}
PAYMENT_LABELS = {"cash": "Cash", "card_present": "Card (in person)", "card_online": "Card (online)",
                  "gift_card": "Gift card"}
CLASS_LABELS = {"food": "Food", "beverage": "Beverages", "alcohol": "Alcohol", "other": "Other"}
DEPARTMENT_LABELS = {"front_of_house": "Front of house", "back_of_house": "Back of house",
                     "management": "Management", "unassigned": "No department"}


@dataclass(frozen=True)
class Query:
    location_ids: tuple[uuid.UUID, ...] = ()
    preset: str = "last_7_days"
    start: date | None = None
    end: date | None = None
    compare: str = "previous"
    compare_start: date | None = None
    compare_end: date | None = None
    channels: tuple[OrderChannel, ...] = ()
    employee_id: uuid.UUID | None = None
    stop_id: uuid.UUID | None = None  # one truck stop (quick service part 2)


@dataclass
class Run:
    """One report request, resolved: locations, periods, windows and the facts for both periods."""
    locations: list[Location]
    period: Period
    compare: Period | None
    partial: bool  # the period includes the business day in progress (comparison cut at the same time of day)
    cur: Facts
    prev: Facts | None
    perms: frozenset[str]
    query: Query
    generated_at: datetime
    layout: Layout = field(default_factory=Layout)

    def cards(self, keys: list[str], *, arrange: bool = False) -> list[dict]:
        """KPI cards the caller may see, with the tenant's labels and targets (``arrange``: dashboards also drop
        hidden KPIs and follow the tenant's order)."""
        return self.layout.decorate(kpis.cards(keys, self.cur, self.prev, self.perms), self.locations,
                                    self.cur.business_days, arrange=arrange)

    def meta(self) -> dict:
        return {
            "locations": [{"id": loc.id, "name": loc.name} for loc in self.locations],
            "period": {"preset": self.query.preset, "start": self.period.start, "end": self.period.end,
                       "days": self.period.days, "partial": self.partial},
            "comparison": ({"mode": self.query.compare, "start": self.compare.start, "end": self.compare.end,
                            "days": self.compare.days} if self.compare else None),
            "filters": {"channels": [c.value for c in self.query.channels],
                        "employee_id": self.query.employee_id, "stop_id": self.query.stop_id},
            "generated_at": self.generated_at,
            "permissions": sorted(p for p in self.perms if p.startswith("analytics.")),
        }


def locations_for(ctx: Ctx, ids: tuple[uuid.UUID, ...]) -> list[Location]:
    """The locations a report covers. Several locations (or all of them) need analytics.compare."""
    p = ctx.principal
    if not ids:
        if not p.has(P.ANALYTICS_COMPARE):
            raise AppError("Choose a location", code="location_required")
        locs = [loc for loc in ctx.db.scalars(select(Location).where(Location.is_active.is_(True))
                                              .order_by(Location.name)) if p.can_access_location(loc.id)]
        if not locs:
            raise Forbidden("No access to any location", code="location_denied")
        return locs
    if len(set(ids)) > 1:
        p.require(P.ANALYTICS_COMPARE)
    out = []
    for lid in dict.fromkeys(ids):
        p.require_location(lid)
        loc = ctx.db.get(Location, lid)
        if loc is None:
            raise NotFound("Location not found")
        out.append(loc)
    return out


def _windows(locs: list[Location], p: Period, cut: timedelta | None = None,
             now: datetime | None = None) -> tuple[list[Window], int]:
    out, days = [], 0
    for loc in locs:
        h = Hours.of(loc)
        start, end = h.bounds(p.start, p.end)
        if cut is not None:  # same time into the last day as now is into today
            end = min(end, h.day_start(p.end) + cut)
        if now is not None:
            end = min(end, now)
        out.append(Window(loc, start, end))
        last = min(p.end, h.day_of(now)) if now else p.end
        days = max(days, sum(1 for i in range((last - p.start).days + 1)
                             if h.is_open_day(p.start + timedelta(days=i))))
    return out, days


def run(ctx: Ctx, q: Query) -> Run:
    ctx.principal.require(P.ANALYTICS_VIEW)
    if q.employee_id:
        ctx.principal.require(P.ANALYTICS_LABOUR)
    locs = locations_for(ctx, q.location_ids)
    now = utcnow()
    primary = Hours.of(locs[0])
    today = primary.day_of(now)
    try:
        per = period(q.preset, today, q.start, q.end)
        cmp = comparison(per, q.preset, q.compare, q.compare_start, q.compare_end)
    except ValueError as e:
        raise AppError(str(e), code="invalid_period") from None
    if per.start > today:
        raise AppError("The period has not started yet", code="invalid_period")
    partial = per.end >= today
    catalog = Catalog.load(ctx.db)
    f = Filters(q.channels, q.employee_id, q.stop_id)
    w, days = _windows(locs, per, now=now)
    cur = collect(ctx.db, w, f, catalog=catalog, business_days=days)
    prev = None
    if cmp:
        cut = now - primary.day_start(today) if partial and cmp.end < today else None
        pw, pdays = _windows(locs, cmp, cut=cut, now=now)
        prev = collect(ctx.db, pw, f, catalog=catalog, business_days=pdays)
    return Run(locs, per, cmp, partial, cur, prev, ctx.principal.permissions, q, now, Layout.load(ctx.db))


# ---------- shaping ----------
def _daily(r: Run) -> list[dict]:
    rows = []
    for i in range(r.period.days):
        d = r.period.start + timedelta(days=i)
        b = r.cur.by_day.get(d.isoformat())
        row = {"day": d, "net_cents": b.net if b else 0, "orders": b.orders if b else 0}
        if r.compare and r.prev is not None:
            pd = r.compare.start + timedelta(days=i)
            pb = r.prev.by_day.get(pd.isoformat())
            row |= {"compare_day": pd if pd <= r.compare.end else None,
                    "compare_net_cents": (pb.net if pb else 0) if pd <= r.compare.end else None}
        rows.append(row)
    return rows


def _hourly(f: Facts) -> list[dict]:
    """Average net sales per open day by the local hour orders closed."""
    days = max(f.business_days, 1)
    return [{"hour": h, "net_cents": round(f.by_hour[h].net / days) if h in f.by_hour else 0,
             "orders": round(f.by_hour[h].orders / days, 1) if h in f.by_hour else 0} for h in range(24)]


def _channels(cur: Facts, prev: Facts | None) -> list[dict]:
    total = cur.net or 1
    out = []
    for ch in OrderChannel:
        b = cur.by_channel.get(ch.value)
        pb = prev.by_channel.get(ch.value) if prev else None
        out.append({"channel": ch.value, "label": CHANNEL_LABELS[ch.value], "orders": b.orders if b else 0,
                    "net_cents": b.net if b else 0, "share_percent": round((b.net if b else 0) / total * 100, 1),
                    "compare_net_cents": (pb.net if pb else 0) if prev else None})
    return out


def _categories(f: Facts) -> list[dict]:
    cats: dict[str, dict] = {}
    for p in f.products.values():
        c = cats.setdefault(str(p.category_id), {"category_id": p.category_id, "name": p.category, "quantity": 0,
                                                 "gross_cents": 0, "net_cents": 0})
        c["quantity"] += p.quantity
        c["gross_cents"] += p.gross
        c["net_cents"] += p.net
    total = sum(c["net_cents"] for c in cats.values()) or 1
    out = sorted(cats.values(), key=lambda c: -c["net_cents"])
    for c in out:
        c["share_percent"] = round(c["net_cents"] / total * 100, 1)
    return out


def _classes(f: Facts) -> list[dict]:
    by = f.sales_by_class()
    total = sum(by.values()) or 1
    return [{"sales_class": c.value, "label": CLASS_LABELS[c.value], "net_cents": by[c.value],
             "share_percent": round(by[c.value] / total * 100, 1)} for c in SalesClass]


def _products(f: Facts, limit: int | None = None) -> list[dict]:
    rows = sorted(f.products.values(), key=lambda p: (-p.net, p.name))
    total = sum(p.net for p in rows) or 1
    out = [{"product_id": p.product_id, "name": p.name, "category": p.category, "sales_class": p.sales_class.value,
            "quantity": p.quantity, "gross_cents": p.gross, "net_cents": p.net,
            "share_percent": round(p.net / total * 100, 1), "has_recipe": p.has_recipe} for p in rows]
    return out[:limit] if limit else out


def _payments(f: Facts) -> list[dict]:
    total = sum(v["amount_cents"] for v in f.payments.values()) or 1
    return [{"method": m, "label": PAYMENT_LABELS.get(m, m), **v,
             "share_percent": round(v["amount_cents"] / total * 100, 1)}
            for m, v in sorted(f.payments.items(), key=lambda x: -x[1]["amount_cents"])]


def _employees(ctx: Ctx, f: Facts) -> list[dict]:
    ids = list(f.by_employee)
    emps = {e.id: e for e in ctx.db.scalars(select(Employee).where(Employee.id.in_(ids)))} if ids else {}
    rows = []
    for eid, b in f.by_employee.items():
        e = emps.get(eid)
        name = (e.display_name or f"{e.first_name} {e.last_name}".strip()) if e else "Former employee"
        rows.append({"employee_id": eid, "name": name, "orders": b.orders, "net_cents": b.net,
                     "average_cents": round(b.net / b.orders) if b.orders else None})
    return sorted(rows, key=lambda r: -r["net_cents"])


def _locations(r: Run) -> list[dict]:
    names = {loc.id: loc.name for loc in r.locations}
    return [{"location_id": lid, "name": names.get(lid, ""), "orders": b.orders, "net_cents": b.net}
            for lid, b in sorted(r.cur.by_location.items(), key=lambda x: -x[1].net)]


def _departments(f: Facts) -> list[dict]:
    return [{"department": k, "label": DEPARTMENT_LABELS.get(k, k), "hours": round(v["hours"], 1),
             "cost_cents": int(v["cost_cents"])} for k, v in sorted(f.labour_by_department.items())]


def dashboard_keys(ctx: Ctx) -> list[str]:
    """The user's own choice of overview cards (Phase 7c), or the primary KPIs."""
    from app.models import DashboardPreference

    pref = ctx.db.get(DashboardPreference, ctx.principal.employee_id) if ctx.principal.employee_id else None
    keys = [k for k in (pref.cards or []) if k in kpis.KPIS] if pref else []
    return keys or kpis.PRIMARY


def dashboard(ctx: Ctx, r: Run) -> dict:
    out = {**r.meta(), "cards": r.cards(dashboard_keys(ctx), arrange=True),
           "daily": _daily(r), "hourly": _hourly(r.cur), "channels": _channels(r.cur, r.prev),
           "categories": _categories(r.cur), "sales_classes": _classes(r.cur), "payments": _payments(r.cur),
           "top_products": _products(r.cur, 10)}
    if len(r.locations) > 1:
        out["by_location"] = _locations(r)
    return out


def sales(ctx: Ctx, r: Run) -> dict:
    out = {**r.meta(), "totals": r.cards(kpis.SALES), "daily": _daily(r),
           "hourly": _hourly(r.cur), "channels": _channels(r.cur, r.prev), "categories": _categories(r.cur),
           "sales_classes": _classes(r.cur), "products": _products(r.cur), "payments": _payments(r.cur)}
    if P.ANALYTICS_LABOUR in r.perms:
        out["employees"] = _employees(ctx, r.cur)
    if len(r.locations) > 1:
        out["by_location"] = _locations(r)
    if any(loc.truck_stops for loc in r.locations) or any(k is not None for k in r.cur.by_stop):
        # labour by stop only on the unfiltered report: hours are not split by channel, server or stop
        out["by_stop"] = _stops(ctx, r.cur, labour=P.ANALYTICS_LABOUR in r.perms and not r.cur.filtered)
    return out


def _stops(ctx: Ctx, f: Facts, *, labour: bool = False) -> list[dict]:
    """Sales, tips and items at each truck stop; orders sold at no stop make the last row, so the rows add up to the
    period's net sales. With ``labour``: each stop's share of staff hours and cost (by the clock time shifts
    overlapped the stop; driving and prep outside stops is under no stop)."""
    from app.models import TruckStop

    keys = set(f.by_stop) | (set(f.labour_by_stop) if labour else set())
    ids = [k for k in keys if k is not None]
    stops = {s.id: s for s in ctx.db.scalars(select(TruckStop).where(TruckStop.id.in_(ids)))} if ids else {}
    rows = []
    for sid in keys:
        b = f.by_stop[sid] if sid in f.by_stop else Bucket()
        s = stops.get(sid)
        items = f.stop_items.get(sid, {})
        lab = f.labour_by_stop.get(sid, {"hours": 0.0, "cost_cents": 0}) if labour else None
        rows.append({
            "stop_id": sid, "place_name": s.place_name if s else ("Former stop" if sid else "No stop"),
            "address": s.address if s else None, "starts_at": s.starts_at if s else None,
            "ends_at": s.ends_at if s else None, "orders": b.orders, "net_cents": b.net, "tips_cents": b.tips,
            "average_cents": round(b.net / b.orders) if b.orders else None, "items": sum(items.values()),
            "top_items": [{"name": n, "quantity": q}
                          for n, q in sorted(items.items(), key=lambda x: (-x[1], x[0]))[:5]],
            "labour_hours": round(lab["hours"], 2) if lab is not None else None,
            "labour_cents": int(lab["cost_cents"]) if lab is not None else None,
            "labour_percent": (round(100 * lab["cost_cents"] / b.net, 1) if lab is not None and b.net > 0 else None),
        })
    return sorted(rows, key=lambda r: (r["stop_id"] is None, r["starts_at"].timestamp() if r["starts_at"] else 0))


def financial(ctx: Ctx, r: Run) -> dict:
    ctx.principal.require(P.ANALYTICS_FINANCIAL)
    out = {**r.meta(), "totals": r.cards(kpis.FINANCIAL),
           "notes": ["Gross profit and cost of goods are operational estimates from recipes and the stock ledger, "
                     "not accounting figures. Operating expenses are not recorded, so net profit is not shown."]}
    if P.ANALYTICS_LABOUR in r.perms:
        out["labour_by_department"] = _departments(r.cur)
    return out
