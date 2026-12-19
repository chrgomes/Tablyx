"""Operations analytics (Phase 7b): kitchen, menu engineering, inventory, front of house and labour reports, and the
server's own shift summary.

Each report reads the same business-day windows as the sales reports (``service.run``) and returns
``{totals: KPI cards, summary: [figures], tables: [{key, title, columns, rows, note}]}``. Tables describe their own
columns, so the Reports page and the CSV/Excel/PDF exports render every report the same way.
"""
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from statistics import mean

from sqlalchemy import func, literal_column, select

from app.core.deps import Ctx, utcnow
from app.core.errors import AppError
from app.core.permissions import P
from app.models import (
    DiningTable,
    Employee,
    EmployeeLocation,
    FloorArea,
    InventoryItem,
    InventoryStock,
    ItemRemake,
    KitchenSettings,
    KitchenTicket,
    KitchenTicketItem,
    Location,
    Order,
    OrderItem,
    Shift,
    StockMovement,
    TimeEntry,
)
from app.models.enums import (
    ERROR_CODES,
    MovementKind,
    OrderChannel,
    OrderItemStatus,
    OrderStatus,
    TicketStatus,
)
from app.modules.analytics import kpis
from app.modules.analytics.business_day import Hours
from app.modules.analytics.facts import Filters, Window, collect
from app.modules.analytics.service import CLASS_LABELS, Run, _departments, _windows
from app.modules.staff.service import emp_name, worked_seconds

VOID_LABELS = {
    "customer_changed_mind": "Customer changed their mind", "wrong_item_entered": "Wrong item entered",
    "made_incorrectly": "Made incorrectly", "quality": "Quality", "long_wait": "Long wait",
    "out_of_stock": "Out of stock", "other": "Other", "none": "No reason code",
}
QUADRANTS = {"star": "Star", "plowhorse": "Plowhorse", "puzzle": "Puzzle", "dog": "Dog"}
LATE_GRACE = timedelta(minutes=5)


def col(key: str, label: str, unit: str = "text") -> dict:
    """A table column. unit: text | count | cents | percent | minutes | hours | date."""
    return {"key": key, "label": label, "unit": unit}


def table(key: str, title: str, columns: list[dict], rows: list[dict], note: str | None = None) -> dict:
    return {"key": key, "title": title, "columns": columns, "rows": rows, "note": note}


def fig(label: str, value, unit: str, note: str | None = None, key: str | None = None) -> dict:  # noqa: ANN001
    return {"key": key or label.lower().replace(" ", "_"), "label": label, "value": value, "unit": unit, "note": note}


def _wins(r: Run) -> list[Window]:
    return _windows(r.locations, r.period, now=r.generated_at)[0]


def _base(r: Run, keys: list[str]) -> dict:
    return {**r.meta(), "totals": kpis.cards(keys, r.cur, r.prev, r.perms)}


def _minutes(seconds: float | None) -> float | None:
    return round(seconds / 60, 1) if seconds is not None else None


def _p90(values: list[float]) -> float | None:
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(0.9 * (len(v) - 1))))]


# ---------- kitchen ----------
def kitchen(ctx: Ctx, r: Run) -> dict:
    """Ticket times by station, by item and by hour; late tickets; remakes and void reasons."""
    db = ctx.db
    stations: dict[str, list[float]] = defaultdict(list)
    late: dict[str, int] = defaultdict(int)
    hours: dict[int, list[float]] = defaultdict(list)
    items: dict[str, dict] = {}
    remakes: dict[str, dict] = {}
    codes: dict[str, int] = defaultdict(int)
    late_after = 12
    for w in _wins(r):
        h = Hours.of(w.location)
        la = db.scalar(select(KitchenSettings.late_after_minutes).where(
            KitchenSettings.location_id == w.location.id)) or 12
        late_after = la
        tq = select(KitchenTicket.id, KitchenTicket.station_name, KitchenTicket.fired_at, KitchenTicket.done_at).where(
            KitchenTicket.location_id == w.location.id, KitchenTicket.status == TicketStatus.DONE,
            KitchenTicket.done_at.is_not(None), KitchenTicket.fired_at >= w.start, KitchenTicket.fired_at < w.end)
        if r.query.channels:
            tq = tq.where(KitchenTicket.channel.in_(r.query.channels))
        done = {}
        for tid, station, fired, finished in db.execute(tq).all():
            secs = (finished - fired).total_seconds()
            done[tid] = (fired, finished)
            stations[station].append(secs)
            late[station] += secs > la * 60
            hours[fired.astimezone(h.tz).hour].append(secs)
        if done:
            for tid, name, qty, ready in db.execute(select(
                    KitchenTicketItem.ticket_id, KitchenTicketItem.name, KitchenTicketItem.quantity,
                    KitchenTicketItem.ready_at).where(KitchenTicketItem.ticket_id.in_(list(done)),
                                                     KitchenTicketItem.voided_at.is_(None))).all():
                fired, finished = done[tid]
                it = items.setdefault(name, {"name": name, "quantity": 0, "secs": []})
                it["quantity"] += qty
                it["secs"].append(((ready or finished) - fired).total_seconds())
        rq = select(ItemRemake.name, ItemRemake.code, func.count(), func.sum(ItemRemake.quantity)).join(
            Order, Order.id == ItemRemake.order_id).where(
            ItemRemake.location_id == w.location.id, ItemRemake.created_at >= w.start, ItemRemake.created_at < w.end)
        if r.query.channels:
            rq = rq.where(Order.channel.in_(r.query.channels))
        for name, code, n, qty in db.execute(rq.group_by(ItemRemake.name, ItemRemake.code)).all():
            x = remakes.setdefault(name, {"name": name, "remakes": 0, "quantity": 0, "reasons": defaultdict(int)})
            x["remakes"] += n
            x["quantity"] += int(qty)
            x["reasons"][code.value] += n
            codes[code.value] += n
        vq = select(OrderItem.void_code, func.count()).join(Order, Order.id == OrderItem.order_id).where(
            Order.location_id == w.location.id, OrderItem.status == OrderItemStatus.VOIDED,
            OrderItem.sent_at.is_not(None), OrderItem.voided_at >= w.start, OrderItem.voided_at < w.end)
        if r.query.channels:
            vq = vq.where(Order.channel.in_(r.query.channels))
        void_codes = dict(db.execute(vq.group_by(OrderItem.void_code)).all())
        for code, n in void_codes.items():
            codes[f"void:{code.value if code else 'none'}"] += n

    station_rows = [{
        "station": s, "tickets": len(v), "average_minutes": _minutes(mean(v)), "p90_minutes": _minutes(_p90(v)),
        "late": late[s], "late_percent": round(late[s] / len(v) * 100, 1)} for s, v in sorted(stations.items())]
    item_rows = sorted(({
        "item": i["name"], "quantity": i["quantity"], "average_minutes": _minutes(mean(i["secs"])),
        "p90_minutes": _minutes(_p90(i["secs"])),
        "remakes": remakes.get(i["name"], {}).get("remakes", 0)} for i in items.values()),
        key=lambda x: -(x["average_minutes"] or 0))
    hour_rows = [{"hour": f"{hr:02d}:00", "tickets": len(v), "average_minutes": _minutes(mean(v))}
                 for hr, v in sorted(hours.items())]
    remake_rows = sorted(({"item": x["name"], "remakes": x["remakes"], "quantity": x["quantity"],
                           "reasons": ", ".join(f"{VOID_LABELS[c]} ({n})" for c, n in sorted(x["reasons"].items()))}
                          for x in remakes.values()), key=lambda x: -x["remakes"])
    reason_rows = []
    for key, n in sorted(codes.items(), key=lambda x: -x[1]):
        kind, code = ("Void", key[5:]) if key.startswith("void:") else ("Remake", key)
        reason_rows.append({"kind": kind, "reason": VOID_LABELS[code], "count": n,
                            "error": "Yes" if code in {c.value for c in ERROR_CODES} else "No"})
    out = _base(r, ["average_ticket_minutes", "tickets_late", "order_accuracy", "remake_rate", "remakes", "voids"])
    out["summary"] = [fig("Late after", late_after, "minutes", "Kitchen settings: a ticket is late after this")]
    out["tables"] = [
        table("stations", "By station", [col("station", "Station"), col("tickets", "Tickets", "count"),
                                         col("average_minutes", "Average", "minutes"),
                                         col("p90_minutes", "9 in 10 within", "minutes"),
                                         col("late", "Late", "count"), col("late_percent", "Late %", "percent")],
              station_rows),
        table("items", "By item (slowest first)", [col("item", "Item"), col("quantity", "Quantity", "count"),
                                                   col("average_minutes", "Average", "minutes"),
                                                   col("p90_minutes", "9 in 10 within", "minutes"),
                                                   col("remakes", "Remakes", "count")], item_rows,
              "Time from the ticket reaching the kitchen to the item marked ready (or the ticket bumped)."),
        table("hours", "By hour fired", [col("hour", "Hour"), col("tickets", "Tickets", "count"),
                                         col("average_minutes", "Average", "minutes")], hour_rows),
        table("remakes", "Remakes", [col("item", "Item"), col("remakes", "Remakes", "count"),
                                     col("quantity", "Quantity", "count"), col("reasons", "Reasons")], remake_rows),
        table("reasons", "Void and remake reasons", [col("kind", "Kind"), col("reason", "Reason"),
                                                     col("count", "Count", "count"),
                                                     col("error", "Counts against accuracy")], reason_rows),
    ]
    return out


# ---------- menu engineering ----------
def menu(ctx: Ctx, r: Run) -> dict:
    """Menu engineering per category: popularity (share of the category's items sold) against contribution margin
    (net price − recipe cost). Stars, plowhorses, puzzles and dogs."""
    ctx.principal.require(P.ANALYTICS_FINANCIAL)
    db = ctx.db
    cost: dict[str, int] = defaultdict(int)
    for w in _wins(r):
        closed = select(Order.id).where(Order.location_id == w.location.id, Order.status == OrderStatus.CLOSED,
                                        Order.closed_at >= w.start, Order.closed_at < w.end)
        if r.query.channels:
            closed = closed.where(Order.channel.in_(r.query.channels))
        for pid, value in db.execute(select(OrderItem.product_id, func.sum(StockMovement.value_cents)).join(
                OrderItem, OrderItem.id == StockMovement.order_item_id).where(
                OrderItem.order_id.in_(closed), OrderItem.status != OrderItemStatus.VOIDED,
                StockMovement.kind.in_([MovementKind.SALE, MovementKind.SALE_RETURN]))
                .group_by(OrderItem.product_id)).all():
            if pid:
                cost[str(pid)] += -int(value or 0)
    by_cat: dict[str, list[dict]] = defaultdict(list)
    no_recipe = []
    for key, p in r.cur.products.items():
        if p.quantity <= 0:
            continue
        if not p.has_recipe or key not in cost:
            no_recipe.append({"item": p.name, "category": p.category, "quantity": p.quantity, "net_cents": p.net})
            continue
        c = cost[key]
        by_cat[p.category].append({"item": p.name, "category": p.category,
                                   "sales_class": CLASS_LABELS[p.sales_class.value], "quantity": p.quantity,
                                   "net_cents": p.net, "cost_cents": c, "margin_cents": p.net - c,
                                   "unit_margin_cents": round((p.net - c) / p.quantity),
                                   "food_cost_percent": round(c / p.net * 100, 1) if p.net else None})
    rows = []
    for _cat, its in sorted(by_cat.items()):
        qty = sum(i["quantity"] for i in its)
        avg_margin = sum(i["margin_cents"] for i in its) / qty if qty else 0
        threshold = 0.7 / len(its) * 100  # popular: at least 70% of an equal share
        for i in its:
            i["mix_percent"] = round(i["quantity"] / qty * 100, 1)
            popular = i["mix_percent"] >= threshold
            profitable = i["margin_cents"] / i["quantity"] >= avg_margin - 1e-9
            q = ("star" if profitable else "plowhorse") if popular else ("puzzle" if profitable else "dog")
            i["quadrant"] = QUADRANTS[q]
            i["advice"] = {"star": "Keep: protect quality and placement",
                           "plowhorse": "Popular but low margin: review price or portion cost",
                           "puzzle": "Profitable but slow: feature it, rename or reposition",
                           "dog": "Consider replacing or reworking"}[q]
        rows.extend(sorted(its, key=lambda i: (i["category"], -i["margin_cents"])))
    sales_total = sum(p.net for p in r.cur.products.values() if p.quantity > 0) or 0
    covered = sum(i["net_cents"] for i in rows)
    out = _base(r, ["net_sales", "items_sold", "food_cost_percent", "theoretical_cogs", "gross_margin_percent"])
    counts = defaultdict(int)
    for i in rows:
        counts[i["quadrant"]] += 1
    out["summary"] = [fig(f"{name}s", counts[name], "count", key=k) for k, name in QUADRANTS.items()] + [
        fig("Sales with a recipe", round(covered / sales_total * 100, 1) if sales_total else None, "percent",
            _left_out(len(no_recipe)), key="recipe_coverage")]
    out["tables"] = [
        table("engineering", "Menu engineering", [
            col("item", "Item"), col("category", "Category"), col("quadrant", "Quadrant"),
            col("quantity", "Sold", "count"), col("mix_percent", "Mix % of category", "percent"),
            col("net_cents", "Net sales", "cents"), col("cost_cents", "Recipe cost", "cents"),
            col("unit_margin_cents", "Margin per item", "cents"), col("margin_cents", "Total margin", "cents"),
            col("food_cost_percent", "Cost %", "percent"), col("advice", "Suggestion")], rows,
            "Within each category: popular = at least 70% of an equal share of items sold; profitable = margin per "
            "item at or above the category's average. Recipe cost is what the sold items took from stock. "
            "Suggestions are never applied automatically."),
        table("no_recipe", "Sold without a recipe", [col("item", "Item"), col("category", "Category"),
                                                     col("quantity", "Sold", "count"),
                                                     col("net_cents", "Net sales", "cents")],
              sorted(no_recipe, key=lambda i: -i["net_cents"]), "Add recipes under Inventory to include these."),
    ]
    return out


def _left_out(n: int) -> str | None:
    if not n:
        return None
    return "1 item sold without a recipe is left out" if n == 1 else f"{n} items sold without a recipe are left out"


# ---------- inventory ----------
def inventory(ctx: Ctx, r: Run) -> dict:
    """Cost of goods in detail: usage, waste and count variance by stock item, and stock value now."""
    ctx.principal.require(P.ANALYTICS_FINANCIAL)
    db = ctx.db
    by_item: dict[uuid.UUID, dict] = {}
    waste_reasons: dict[str, dict] = {}
    for w in _wins(r):
        for iid, kind, qty, value in db.execute(select(
                StockMovement.item_id, StockMovement.kind, func.sum(StockMovement.quantity),
                func.sum(StockMovement.value_cents)).where(
                StockMovement.location_id == w.location.id, StockMovement.created_at >= w.start,
                StockMovement.created_at < w.end).group_by(StockMovement.item_id, StockMovement.kind)).all():
            x = by_item.setdefault(iid, {"usage_qty": Decimal(0), "usage_cents": 0, "waste_qty": Decimal(0),
                                         "waste_cents": 0, "variance_cents": 0, "received_cents": 0})
            if kind in (MovementKind.SALE, MovementKind.SALE_RETURN):
                x["usage_qty"] -= qty
                x["usage_cents"] -= int(value)
            elif kind == MovementKind.WASTE:
                x["waste_qty"] -= qty
                x["waste_cents"] -= int(value)
            elif kind == MovementKind.COUNT:
                x["variance_cents"] += int(value)
            elif kind == MovementKind.RECEIVE:
                x["received_cents"] += int(value)
        for reason, n, value in db.execute(select(
                func.coalesce(StockMovement.reason, "No reason"), func.count(), func.sum(StockMovement.value_cents))
                .where(StockMovement.location_id == w.location.id, StockMovement.kind == MovementKind.WASTE,
                       StockMovement.created_at >= w.start, StockMovement.created_at < w.end)
                .group_by(StockMovement.reason)).all():
            label = reason.split(":")[0] if reason.startswith(("Remake", "Void")) else reason
            x = waste_reasons.setdefault(label, {"reason": label, "entries": 0, "value_cents": 0})
            x["entries"] += n
            x["value_cents"] -= int(value)
    names = {i.id: i for i in db.scalars(select(InventoryItem).where(InventoryItem.id.in_(list(by_item))))} \
        if by_item else {}

    def qty(v: Decimal) -> float:
        return float(round(v, 2))

    rows = []
    for iid, x in by_item.items():
        it = names.get(iid)
        if not it:
            continue
        rows.append({"item": it.name, "category": it.category or "", "unit": it.unit.value,
                     "usage": qty(x["usage_qty"]), "usage_cents": x["usage_cents"], "waste": qty(x["waste_qty"]),
                     "waste_cents": x["waste_cents"], "variance_cents": x["variance_cents"],
                     "received_cents": x["received_cents"]})
    loc_ids = [loc.id for loc in r.locations]
    value_now = 0
    low = 0
    for on_hand, cost_cents, rp in db.execute(select(
            InventoryStock.on_hand, InventoryItem.cost_cents, InventoryStock.reorder_point).join(
            InventoryItem, InventoryItem.id == InventoryStock.item_id).where(
            InventoryStock.location_id.in_(loc_ids), InventoryItem.is_active.is_(True))).all():
        value_now += int(max(on_hand, 0) * cost_cents)
        low += rp is not None and on_hand <= rp
    out = _base(r, ["cogs", "theoretical_cogs", "waste", "food_cost_percent", "gross_margin_percent"])
    out["summary"] = [fig("Stock value now", value_now, "cents", "On hand × average cost, today", key="stock_value"),
                      fig("Items at or below reorder point", low, "count", key="low_stock"),
                      fig("Count variance", r.cur.count_variance_cents, "cents",
                          "Positive: more counted than expected", key="count_variance")]
    out["tables"] = [
        table("usage", "Usage by stock item", [
            col("item", "Item"), col("category", "Category"), col("unit", "Unit"), col("usage", "Used", "count"),
            col("usage_cents", "Usage cost", "cents"), col("waste", "Wasted", "count"),
            col("waste_cents", "Waste cost", "cents"), col("variance_cents", "Count variance", "cents"),
            col("received_cents", "Received", "cents")], sorted(rows, key=lambda x: -x["usage_cents"])),
        table("waste", "Waste by reason", [col("reason", "Reason"), col("entries", "Entries", "count"),
                                           col("value_cents", "Cost", "cents")],
              sorted(waste_reasons.values(), key=lambda x: -x["value_cents"])),
    ]
    return out


# ---------- front of house ----------
def front_of_house(ctx: Ctx, r: Run) -> dict:
    """Dine-in service: covers, table turns, time seated, time to first order, time between courses, sales per
    seat-hour, and each table."""
    db = ctx.db
    orders = []
    tables: dict[uuid.UUID, dict] = {}
    seat_hours = 0.0
    for w in _wins(r):
        h = Hours.of(w.location)
        areas = dict(db.execute(select(FloorArea.id, FloorArea.name).where(
            FloorArea.location_id == w.location.id)).all())
        seats = 0
        for t in db.scalars(select(DiningTable).where(DiningTable.location_id == w.location.id,
                                                      DiningTable.is_active.is_(True))):
            seats += t.seats
            tables[t.id] = {"table": t.label, "area": areas.get(t.area_id, ""), "seats": t.seats,
                            "location": w.location.name, "orders": 0, "covers": 0, "net_cents": 0, "mins": []}
        open_hours = 0.0
        d = r.period.start
        while d <= r.period.end:
            win = h.window(d)
            if win:
                a, b = max(win[0], w.start), min(win[1], w.end)
                open_hours += max((b - a).total_seconds(), 0) / 3600
            d += timedelta(days=1)
        seat_hours += seats * open_hours
        q = select(Order.id, Order.table_id, Order.opened_at, Order.closed_at, Order.guest_count,
                   Order.subtotal_cents - Order.discount_cents).where(
            Order.location_id == w.location.id, Order.channel == OrderChannel.DINE_IN,
            Order.status == OrderStatus.CLOSED, Order.closed_at >= w.start, Order.closed_at < w.end)
        if r.query.employee_id:
            q = q.where(Order.server_employee_id == r.query.employee_id)
        orders.extend(db.execute(q).all())
    ids = [o[0] for o in orders]
    courses: dict[uuid.UUID, dict[int, datetime]] = defaultdict(dict)
    if ids:
        course_no = func.coalesce(OrderItem.course, literal_column("1"))
        for oid, course, sent in db.execute(select(OrderItem.order_id, course_no, func.min(OrderItem.sent_at)).where(
                OrderItem.order_id.in_(ids), OrderItem.sent_at.is_not(None))
                .group_by(OrderItem.order_id, course_no)).all():
            courses[oid][course] = sent
    seated, first, gaps, covers, net_guests, with_guests, net = [], [], [], 0, 0, 0, 0
    for oid, tid, opened, closed, guests, amount in orders:
        mins = (closed - opened).total_seconds() / 60
        seated.append(mins)
        net += amount
        if guests:
            covers += guests
            net_guests += amount
            with_guests += 1
        c = courses.get(oid)
        if c:
            times = [c[k] for k in sorted(c)]
            first.append((times[0] - opened).total_seconds() / 60)
            gaps.extend((b - a).total_seconds() / 60 for a, b in zip(times, times[1:], strict=False))
        if tid in tables:
            t = tables[tid]
            t["orders"] += 1
            t["covers"] += guests or 0
            t["net_cents"] += amount
            t["mins"].append(mins)
    days = max(r.cur.business_days, 1)
    with_table = sum(t["orders"] for t in tables.values())
    n_tables = len(tables)
    share = round(with_guests / len(orders) * 100, 1) if orders else None
    guest_note = (f"{len(orders) - with_guests} of {len(orders)} dine-in orders have no guest count"
                  if orders and with_guests < len(orders) else None)
    out = _base(r, ["guests", "average_per_guest", "transactions"])
    out["summary"] = [
        fig("Dine-in orders", len(orders), "count", key="dine_in_orders"),
        fig("Covers", covers, "count", guest_note, key="covers"),
        fig("Table turns per table per day", round(with_table / n_tables / days, 2) if n_tables else None, "count",
            "Closed dine-in checks on a table ÷ tables ÷ open days", key="table_turns"),
        fig("Average time seated", round(mean(seated), 1) if seated else None, "minutes",
            "Check opened to closed", key="seated_minutes"),
        fig("Time to first order", round(mean(first), 1) if first else None, "minutes",
            "Check opened to first items sent to the kitchen", key="first_order_minutes"),
        fig("Time between courses", round(mean(gaps), 1) if gaps else None, "minutes",
            "Between the first send of one course and the next (orders with courses only)", key="course_gap_minutes"),
        fig("Net sales per cover", round(net_guests / covers) if covers else None, "cents", guest_note,
            key="net_per_cover"),
        fig("Net sales per seat-hour", round(net / seat_hours) if seat_hours else None, "cents",
            "Dine-in net sales ÷ (seats × open hours)", key="revpash"),
        fig("Guest count recorded", share, "percent", key="guest_share"),
    ]
    rows = [{"table": t["table"], "area": t["area"], "location": t["location"], "seats": t["seats"],
             "orders": t["orders"], "covers": t["covers"], "net_cents": t["net_cents"],
             "turns_per_day": round(t["orders"] / days, 2),
             "average_minutes": round(mean(t["mins"]), 1) if t["mins"] else None} for t in tables.values()]
    cols = [col("table", "Table"), col("area", "Area")] + ([col("location", "Location")] if len(r.locations) > 1
                                                          else []) + [
        col("seats", "Seats", "count"), col("orders", "Checks", "count"), col("covers", "Covers", "count"),
        col("net_cents", "Net sales", "cents"), col("turns_per_day", "Turns per day", "count"),
        col("average_minutes", "Average seated", "minutes")]
    out["tables"] = [table("tables", "By table", cols, sorted(rows, key=lambda x: -x["net_cents"]),
                           "Dine-in checks closed in the period. Net sales before refunds.")]
    return out


# ---------- labour ----------
def labour(ctx: Ctx, r: Run) -> dict:
    """Scheduled against actual hours per employee, late starts, missed shifts, labour cost and turnover."""
    ctx.principal.require(P.ANALYTICS_LABOUR)
    db = ctx.db
    now = utcnow()
    emp: dict[uuid.UUID, dict] = {}

    def row(eid: uuid.UUID) -> dict:
        return emp.setdefault(eid, {"scheduled": 0.0, "actual": 0.0, "late": 0, "missed": 0, "unscheduled": 0,
                                    "cost": 0, "no_rate": False})
    for w in _wins(r):
        shifts = db.scalars(select(Shift).where(Shift.location_id == w.location.id, Shift.published.is_(True),
                                                Shift.starts_at >= w.start, Shift.starts_at < w.end)).all()
        entries = db.scalars(select(TimeEntry).where(TimeEntry.location_id == w.location.id,
                                                     TimeEntry.clock_in_at >= w.start - timedelta(hours=4),
                                                     TimeEntry.clock_in_at < w.end)).all()
        if r.query.employee_id:
            shifts = [s for s in shifts if s.employee_id == r.query.employee_id]
            entries = [e for e in entries if e.employee_id == r.query.employee_id]
        matched: set[uuid.UUID] = set()
        for s in shifts:
            x = row(s.employee_id)
            x["scheduled"] += (s.ends_at - s.starts_at).total_seconds() / 3600
            mine = [e for e in entries if e.employee_id == s.employee_id and e.id not in matched
                    and e.clock_in_at < s.ends_at and (e.clock_out_at or now) > s.starts_at - timedelta(hours=2)]
            if mine:
                e = min(mine, key=lambda e: abs((e.clock_in_at - s.starts_at).total_seconds()))
                matched.add(e.id)
                x["late"] += e.clock_in_at > s.starts_at + LATE_GRACE
            elif s.ends_at < now:
                x["missed"] += 1
        for e in entries:
            if e.clock_in_at < w.start:
                continue
            x = row(e.employee_id)
            hrs = worked_seconds(e) / 3600
            x["actual"] += hrs
            x["unscheduled"] += e.id not in matched
    people = {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(list(emp))))} if emp else {}
    for eid, x in emp.items():
        e = people.get(eid)
        if e and e.hourly_rate_cents:
            x["cost"] = int(x["actual"] * e.hourly_rate_cents)
        else:
            x["no_rate"] = x["actual"] > 0
    sales = r.cur.by_employee
    rows = []
    for eid, x in emp.items():
        e = people.get(eid)
        b = sales.get(eid)
        rows.append({"employee": emp_name(e) if e else "Former employee", "role": e.role.name if e else "",
                     "scheduled_hours": round(x["scheduled"], 2), "actual_hours": round(x["actual"], 2),
                     "variance_hours": round(x["actual"] - x["scheduled"], 2), "late_starts": x["late"],
                     "missed_shifts": x["missed"], "unscheduled_shifts": x["unscheduled"],
                     "labour_cost_cents": None if x["no_rate"] else x["cost"],
                     "net_sales_cents": b.net if b else 0,
                     "sales_per_hour_cents": round(b.net / x["actual"]) if b and x["actual"] >= 0.25 else None})
    rows.sort(key=lambda x: (-x["actual_hours"], x["employee"]))
    sched = sum(x["scheduled"] for x in emp.values())
    actual = sum(x["actual"] for x in emp.values())
    turnover = _turnover(db, r) if not r.query.employee_id else None
    out = _base(r, ["labour_hours", "labour_cost", "labour_cost_percent", "sales_per_labour_hour"])
    out["summary"] = [
        fig("Scheduled hours", round(sched, 1), "hours", "Published shifts starting in the period", key="scheduled"),
        fig("Actual hours", round(actual, 1), "hours", key="actual"),
        fig("Schedule variance", round(actual - sched, 1), "hours", "Actual − scheduled", key="variance"),
        fig("Late starts", sum(x["late"] for x in emp.values()), "count",
            f"Clocked in more than {int(LATE_GRACE.total_seconds() // 60)} minutes after the shift start",
            key="late_starts"),
        fig("Missed shifts", sum(x["missed"] for x in emp.values()), "count", "Published shifts with no clock-in",
            key="missed_shifts"),
    ]
    if turnover:
        out["summary"].append(turnover)
    out["tables"] = [
        table("employees", "Scheduled vs actual", [
            col("employee", "Employee"), col("role", "Role"), col("scheduled_hours", "Scheduled", "hours"),
            col("actual_hours", "Actual", "hours"), col("variance_hours", "Variance", "hours"),
            col("late_starts", "Late starts", "count"), col("missed_shifts", "Missed", "count"),
            col("unscheduled_shifts", "Unscheduled", "count"), col("labour_cost_cents", "Labour cost", "cents"),
            col("net_sales_cents", "Net sales (as server)", "cents"),
            col("sales_per_hour_cents", "Sales per hour", "cents")], rows,
            "Labour cost is blank for employees without an hourly rate."),
        table("departments", "By department", [col("department", "Department"), col("hours", "Hours", "hours"),
                                               col("cost_cents", "Cost", "cents")],
              [{"department": d["label"], "hours": d["hours"], "cost_cents": d["cost_cents"]}
               for d in _departments(r.cur)]),
    ]
    return out


def _turnover(db, r: Run) -> dict:  # noqa: ANN001
    """Separations in the period ÷ average headcount (start and end) × 100, for staff at these locations."""
    loc_ids = {loc.id for loc in r.locations}
    linked = set(db.scalars(select(EmployeeLocation.employee_id).where(EmployeeLocation.location_id.in_(loc_ids))))
    people = [e for e in db.scalars(select(Employee)) if e.id in linked or e.role.all_locations]
    tz = Hours.of(r.locations[0]).tz
    # dates, not business days: a period running to now counts departures dated today, even before opening
    today = utcnow().astimezone(tz).date()
    start, end = r.period.start, (today if r.partial else min(r.period.end, today))

    def employed(e: Employee, d) -> bool:  # noqa: ANN001
        began = e.hired_on or e.created_at.astimezone(tz).date()
        return began <= d and (e.ended_on is None or e.ended_on >= d)
    head_start = sum(employed(e, start) for e in people)
    head_end = sum(employed(e, end) for e in people)
    left = sum(1 for e in people if e.ended_on and start <= e.ended_on <= end)
    avg = (head_start + head_end) / 2
    missing = sum(1 for e in people if e.hired_on is None)
    note = f"{missing} employees have no start date (their record's creation date is used)" if missing else None
    return fig("Turnover", round(left / avg * 100, 1) if avg else None, "percent",
               (f"{left} left; average headcount {avg:g}. " + (note or "")).strip(), key="turnover")


# ---------- the server's own shift ----------
def my_shift(ctx: Ctx) -> dict:
    """What the signed-in employee did today at this terminal's location: their checks, sales, tips and hours.
    No analytics permission is needed: it only ever shows the caller's own figures."""
    p = ctx.principal
    if p.location_id is None or p.employee_id is None:
        raise AppError("Sign in at a terminal to see your shift", code="terminal_required")
    loc = ctx.db.get(Location, p.location_id)
    h = Hours.of(loc)
    now = utcnow()
    day = h.day_of(now)
    start = h.day_start(day)
    f = collect(ctx.db, [Window(loc, start, now)], Filters(employee_id=p.employee_id), business_days=1)
    entries = ctx.db.scalars(select(TimeEntry).where(TimeEntry.employee_id == p.employee_id,
                                                     TimeEntry.location_id == loc.id,
                                                     TimeEntry.clock_in_at >= start)).all()
    open_checks = ctx.db.execute(select(func.count(), func.coalesce(func.sum(Order.total_cents - Order.paid_cents), 0))
                                 .where(Order.location_id == loc.id, Order.server_employee_id == p.employee_id,
                                        Order.status.in_([OrderStatus.OPEN, OrderStatus.HELD]))).one()
    top = sorted(f.products.values(), key=lambda x: -x.quantity)[:5]
    return {
        "business_day": day, "location": loc.name, "generated_at": now,
        "checks": f.orders, "net_sales_cents": f.net, "guests": f.guests,
        "average_check_cents": round(f.net / f.orders) if f.orders else None,
        "tips_cents": f.tips, "items_sold": f.items_sold, "discounts_cents": f.discounts,
        "voided_items": f.voided_items, "remakes": f.remakes,
        "hours": round(sum(worked_seconds(e) for e in entries) / 3600, 2),
        "on_clock": any(e.clock_out_at is None for e in entries),
        "open_checks": open_checks[0], "open_balance_cents": int(open_checks[1]),
        "top_items": [{"name": x.name, "quantity": x.quantity} for x in top],
    }


REPORTS = {"kitchen": kitchen, "menu": menu, "inventory": inventory, "front_of_house": front_of_house,
           "labour": labour}
