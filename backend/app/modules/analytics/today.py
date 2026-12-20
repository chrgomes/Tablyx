"""The live "Today" dashboard (Phase 7): the business day in progress at one location, compared with the same
weekday last week up to the same time, plus what needs attention now. Sales figures come from the same KPI engine
as reports; the live counts (open checks, kitchen, staff, stock, drawers, what is coming up) are read directly.
Sections the user's permissions do not cover are left out of the response."""
import uuid
from datetime import timedelta

from sqlalchemy import distinct, func, select

from app.core.deps import Ctx, utcnow
from app.core.permissions import P
from app.models import (
    AlertEvent,
    CashDrawerSession,
    CateringEvent,
    DiningTable,
    Employee,
    InventoryItem,
    InventoryStock,
    KitchenSettings,
    KitchenTicket,
    Order,
    TimeEntry,
)
from app.models.enums import CateringStatus, DrawerStatus, OnlineState, OrderStatus, TicketStatus
from app.modules.analytics.business_day import Hours
from app.modules.analytics.facts import Window, collect
from app.modules.analytics.kpis import KPIS, allowed
from app.modules.analytics.service import Query, _channels, _products, locations_for, run
from app.modules.staff.service import expected_cents

TODAY_CARDS = ["net_sales", "transactions", "average_transaction", "guests", "labour_cost_percent",
               "average_ticket_minutes"]


def today(ctx: Ctx, location_id: uuid.UUID) -> dict:
    p = ctx.principal
    p.require(P.ANALYTICS_VIEW)
    loc = locations_for(ctx, (location_id,))[0]
    day = Hours.of(loc).day_of(utcnow())
    r = run(ctx, Query(location_ids=(location_id,), preset="today", compare="custom",
                       compare_start=day - timedelta(days=7), compare_end=day - timedelta(days=7)))
    loc = r.locations[0]
    h = Hours.of(loc)
    now = r.generated_at
    window = h.window(day)
    # last week's whole day, for the hourly line
    lw = day - timedelta(days=7)
    s, e = h.bounds(lw, lw)
    full_prev = collect(ctx.db, [Window(loc, s, e)])

    def hourly() -> list[dict]:
        start_hour = h.day_start(day).hour
        rows = []
        for i in range(24):
            hr = (start_hour + i) % 24
            cur = r.cur.by_hour.get(hr)
            prv = full_prev.by_hour.get(hr)
            rows.append({"hour": hr, "net_cents": cur.net if cur else 0, "compare_net_cents": prv.net if prv else 0})
        return rows

    out: dict = {
        "location": {"id": loc.id, "name": loc.name, "timezone": loc.timezone},
        "business_day": day, "opens_at": window[0] if window else None, "closes_at": window[1] if window else None,
        "day_start": h.day_start(day), "generated_at": now, "compare_day": lw,
        "cards": r.cards(TODAY_CARDS, arrange=True),
        "hourly": hourly(), "channels": _channels(r.cur, r.prev), "top_products": _products(r.cur, 5),
    }
    db = ctx.db
    # open checks and tables
    n, value, due = db.execute(select(func.count(), func.coalesce(func.sum(Order.total_cents), 0),
                                      func.coalesce(func.sum(Order.total_cents - Order.paid_cents), 0)).where(
        Order.location_id == loc.id, Order.status.in_([OrderStatus.OPEN, OrderStatus.HELD]))).one()
    in_use = db.scalar(select(func.count(distinct(Order.table_id))).where(
        Order.location_id == loc.id, Order.status.in_([OrderStatus.OPEN, OrderStatus.HELD]),
        Order.table_id.is_not(None))) or 0
    tables = db.scalar(select(func.count()).select_from(DiningTable).where(
        DiningTable.location_id == loc.id, DiningTable.is_active.is_(True),
        DiningTable.out_of_service.is_(False))) or 0
    out["open_checks"] = {"count": n, "total_cents": int(value), "unpaid_cents": int(due)}
    out["tables"] = {"in_use": in_use, "total": tables}
    # kitchen right now
    ks = db.get(KitchenSettings, loc.id)
    late_after = ks.late_after_minutes if ks else 12
    rows = db.execute(select(KitchenTicket.station_name, KitchenTicket.fired_at).where(
        KitchenTicket.location_id == loc.id, KitchenTicket.status.in_([TicketStatus.NEW, TicketStatus.PREPARING]))
    ).all()
    stations: dict[str, dict] = {}
    for name, fired in rows:
        age = (now - fired).total_seconds() / 60
        st = stations.setdefault(name, {"station": name, "open": 0, "late": 0, "age_total": 0.0})
        st["open"] += 1
        st["age_total"] += age
        st["late"] += age > late_after
    out["kitchen"] = {
        "open_tickets": len(rows), "late_tickets": sum(s["late"] for s in stations.values()),
        "late_after_minutes": late_after,
        "average_age_minutes": round(sum(s["age_total"] for s in stations.values()) / len(rows), 1) if rows else None,
        "stations": [{"station": s["station"], "open": s["open"], "late": s["late"],
                      "average_age_minutes": round(s["age_total"] / s["open"], 1)}
                     for s in sorted(stations.values(), key=lambda s: s["station"])]}
    # staff on the clock
    entries = db.scalars(select(TimeEntry).where(TimeEntry.location_id == loc.id,
                                                 TimeEntry.clock_out_at.is_(None))).all()
    on_break = [e for e in entries if any(b.ended_at is None for b in e.breaks)]
    staff = {"on_clock": len(entries), "on_break": len(on_break)}
    if p.has(P.ANALYTICS_LABOUR) or p.has(P.STAFF_MANAGE):
        names = {e.id: e for e in db.scalars(select(Employee).where(
            Employee.id.in_([x.employee_id for x in on_break])))} if on_break else {}
        staff["breaks"] = []
        for e in on_break:
            b = next(b for b in e.breaks if b.ended_at is None)
            emp = names.get(e.employee_id)
            staff["breaks"].append({"name": (emp.display_name or emp.first_name) if emp else "",
                                    "minutes": round((now - b.started_at).total_seconds() / 60)})
    out["staff"] = staff
    # needs attention
    attention: list[dict] = []
    if p.has(P.INVENTORY_COUNT) or p.has(P.INVENTORY_MANAGE):
        low = db.execute(select(InventoryItem.name, InventoryStock.on_hand, InventoryStock.reorder_point,
                                InventoryStock.par_level, InventoryItem.unit).join(
            InventoryItem, InventoryItem.id == InventoryStock.item_id).where(
            InventoryStock.location_id == loc.id, InventoryItem.is_active.is_(True),
            InventoryStock.reorder_point.is_not(None), InventoryStock.on_hand <= InventoryStock.reorder_point)
            .order_by(InventoryItem.name)).all()
        for name, on_hand, rp, par, unit in low[:6]:
            attention.append({"kind": "low_stock", "severity": "critical" if on_hand <= 0 else "warning",
                              "text": f"Low stock: {name}, {_qty(on_hand)} {unit.value} left (reorder at {_qty(rp)})",
                              "link": "/admin/inventory"})
        if len(low) > 6:
            attention.append({"kind": "low_stock", "severity": "warning",
                              "text": f"{len(low) - 6} more items at or below their reorder point",
                              "link": "/admin/inventory"})
    if r.cur.voided_items or r.cur.voided_orders:
        attention.append({"kind": "voids", "severity": "warning",
                          "text": f"{r.cur.voided_items} voided items today, ${r.cur.voided_items_cents / 100:,.2f}"
                                  + (f"; {r.cur.voided_orders} voided orders" if r.cur.voided_orders else ""),
                          "link": "/admin/orders"})
    if r.cur.refunds_count:
        attention.append({"kind": "refunds", "severity": "info",
                          "text": f"{r.cur.refunds_count} refunds today, ${r.cur.refunds / 100:,.2f}",
                          "link": "/admin/transactions"})
    if p.has(P.CASH_MANAGE):
        for d in db.scalars(select(CashDrawerSession).where(CashDrawerSession.location_id == loc.id,
                                                            CashDrawerSession.status == DrawerStatus.OPEN)):
            local = d.opened_at.astimezone(h.tz)
            attention.append({"kind": "drawer", "severity": "info",
                              "text": f"{d.device_name} drawer open since {local:%-I:%M %p}, cash expected "
                                      f"${expected_cents(d) / 100:,.2f}", "link": "/admin/staff?tab=drawers"})
    if r.cur.tickets_late or out["kitchen"]["late_tickets"]:
        attention.append({"kind": "kitchen", "severity": "warning",
                          "text": f"{out['kitchen']['late_tickets']} kitchen tickets running late now",
                          "link": "/admin/kitchen-performance"})
    for b in staff.get("breaks", []):
        attention.append({"kind": "break", "severity": "info", "text": f"{b['name']} on break for {b['minutes']} min",
                          "link": "/admin/staff"})
    # KPI alerts (Phase 7c): open and not yet acknowledged, first. Alerts and insights are in plans with advanced
    # analytics (Phase 8).
    alerts_now = []
    advanced = "advanced_analytics" in p.features
    open_alerts = (select(AlertEvent).where(AlertEvent.location_id == loc.id, AlertEvent.resolved_at.is_(None),
                                            AlertEvent.acknowledged_at.is_(None))
                   .order_by(AlertEvent.fired_at.desc()).limit(10))
    for ev in db.scalars(open_alerts) if advanced else []:
        k = KPIS.get(ev.kpi_key)
        if k and allowed(k, p.permissions):
            alerts_now.append({"kind": "kpi_alert", "severity": ev.severity.value, "text": ev.message,
                               "link": "/admin/alerts", "alert_id": ev.id})
    # unusual day-close results (Phase 7d), last 3 days, until acknowledged
    from app.modules.analytics import insights

    for i in [] if not advanced else insights.stored(db, [loc.id], p.permissions, open_only=True, limit=5,
                                                     since=r.period.start - timedelta(days=3)):
        alerts_now.append({"kind": "insight", "severity": i.severity.value, "text": i.title,
                           "detail": i.detail, "link": "/admin/insights", "insight_id": i.id})
    out["attention"] = alerts_now + attention
    # coming up
    upcoming: list[dict] = []
    if p.has(P.ORDERS_VIEW_ALL) or p.has(P.ONLINE_MANAGE):
        for o in db.scalars(select(Order).where(
                Order.location_id == loc.id, Order.status.in_([OrderStatus.OPEN, OrderStatus.HELD]),
                Order.online_state.in_([OnlineState.RECEIVED, OnlineState.ACCEPTED]),
                Order.promised_at.is_not(None), Order.promised_at >= now - timedelta(minutes=30),
                Order.promised_at < now + timedelta(hours=4)).order_by(Order.promised_at).limit(8)):
            upcoming.append({"kind": "online", "at": o.promised_at, "title": f"Online order #{o.order_number}",
                             "detail": f"{(o.customer_name or '').split(' ')[0]} · {len(o.items)} items · "
                                       f"{'paid' if o.paid_cents >= o.total_cents else 'pay at pickup'}",
                             "status": o.fulfillment_status.value if o.online_state == OnlineState.ACCEPTED
                             else "received", "link": "/admin/online"})
    if p.has(P.CATERING_MANAGE):
        for ev in db.scalars(select(CateringEvent).where(
                CateringEvent.location_id == loc.id, CateringEvent.serve_at >= now,
                CateringEvent.serve_at < now + timedelta(days=7),
                CateringEvent.status.in_([CateringStatus.ACCEPTED, CateringStatus.CONFIRMED]))
                .order_by(CateringEvent.serve_at).limit(6)):
            upcoming.append({"kind": "catering", "at": ev.serve_at,
                             "title": f"Catering: {ev.event_name or ev.contact_name}",
                             "detail": f"{ev.guest_count} guests", "status": ev.status.value,
                             "link": f"/admin/catering/{ev.id}"})
    out["upcoming"] = upcoming
    return out


def _qty(v) -> str:  # noqa: ANN001
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s or "0"
