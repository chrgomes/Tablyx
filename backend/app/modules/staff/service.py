"""Time clock, tips, staff performance and cash drawers."""
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import Ctx, utcnow
from app.core.errors import AppError, Conflict, Forbidden
from app.models import (
    CashDrawerMovement,
    CashDrawerSession,
    Device,
    Employee,
    Location,
    Order,
    OrderItem,
    Payment,
    Refund,
    StaffSettings,
    TimeBreak,
    TimeEntry,
)
from app.models.enums import (
    DrawerMovementKind,
    DrawerStatus,
    OrderItemStatus,
    OrderStatus,
    PaymentMethod,
    PaymentState,
)


# ---------- settings ----------
def settings(db: Session, location_id: uuid.UUID) -> StaffSettings:
    s = db.get(StaffSettings, location_id)
    return s if s is not None else StaffSettings(
        location_id=location_id, require_clock_in=False, require_cash_drawer=False, default_float_cents=20000,
        tip_pooling=False, tip_role_weights={}, pay_period_days=14, pay_period_anchor="2026-01-05",
        max_shift_hours=16)


def pay_period(s: StaffSettings, today: date) -> tuple[date, date]:
    """The pay period containing ``today``: [start, end) in local dates."""
    anchor = date.fromisoformat(s.pay_period_anchor)
    n = (today - anchor).days // s.pay_period_days
    start = anchor + timedelta(days=n * s.pay_period_days)
    return start, start + timedelta(days=s.pay_period_days)


def local_bounds(tz: str, start: date, end: date) -> tuple[datetime, datetime]:
    z = ZoneInfo(tz)
    return (datetime.combine(start, time(), z).astimezone(UTC), datetime.combine(end, time(), z).astimezone(UTC))


def emp_name(e: Employee | None) -> str:
    if e is None:
        return ""
    return e.display_name or f"{e.first_name} {e.last_name}".strip()


# ---------- time clock ----------
def open_entry(db: Session, employee_id: uuid.UUID, *, lock: bool = False) -> TimeEntry | None:
    q = select(TimeEntry).where(TimeEntry.employee_id == employee_id, TimeEntry.clock_out_at.is_(None))
    if lock:
        q = q.with_for_update()
    return db.scalar(q)


def open_break(entry: TimeEntry) -> TimeBreak | None:
    return next((b for b in entry.breaks if b.ended_at is None), None)


def worked_seconds(entry: TimeEntry, until: datetime | None = None) -> int:
    """Time on the clock minus unpaid breaks."""
    end = entry.clock_out_at or until or utcnow()
    total = (end - entry.clock_in_at).total_seconds()
    for b in entry.breaks:
        if not b.paid:
            total -= ((b.ended_at or end) - b.started_at).total_seconds()
    return max(int(total), 0)


def clock_in(ctx: Ctx) -> TimeEntry:
    p = ctx.principal
    current = open_entry(ctx.db, p.employee_id, lock=True)
    if current is not None:
        if current.location_id != p.location_id:
            loc = ctx.db.get(Location, current.location_id)
            raise Conflict(f"You are clocked in at {loc.name if loc else 'another location'}; clock out there first",
                           code="clocked_in_elsewhere")
        raise Conflict("You are already clocked in", code="already_clocked_in")
    emp = p.employee
    e = TimeEntry(employee_id=p.employee_id, location_id=p.location_id, role_id=emp.role_id, role_name=emp.role.name,
                  clock_in_at=utcnow(), clock_in_device_id=p.device_id)
    ctx.db.add(e)
    ctx.db.flush()
    return e


def clock_out(ctx: Ctx, declared_cash_tips_cents: int = 0) -> TimeEntry:
    p = ctx.principal
    e = open_entry(ctx.db, p.employee_id, lock=True)
    if e is None:
        raise Conflict("You are not clocked in", code="not_clocked_in")
    now = utcnow()
    if (b := open_break(e)) is not None:
        b.ended_at = now
    e.clock_out_at, e.clock_out_device_id = now, p.device_id
    e.declared_cash_tips_cents = declared_cash_tips_cents
    return e


def start_break(ctx: Ctx, paid: bool) -> TimeEntry:
    e = open_entry(ctx.db, ctx.principal.employee_id, lock=True)
    if e is None:
        raise Conflict("Clock in first", code="not_clocked_in")
    if open_break(e) is not None:
        raise Conflict("You are already on a break", code="already_on_break")
    e.breaks.append(TimeBreak(started_at=utcnow(), paid=paid))
    return e


def end_break(ctx: Ctx) -> TimeEntry:
    e = open_entry(ctx.db, ctx.principal.employee_id, lock=True)
    b = open_break(e) if e else None
    if b is None:
        raise Conflict("You are not on a break", code="not_on_break")
    b.ended_at = utcnow()
    return e


def require_on_clock(ctx: Ctx) -> None:
    """POS orders and payments: a location can require the employee to be clocked in (and not on a break)."""
    p = ctx.principal
    if p.scope != "pos" or p.employee_id is None or p.location_id is None:
        return
    s = ctx.db.get(StaffSettings, p.location_id)
    if s is None or not s.require_clock_in:
        return
    e = open_entry(ctx.db, p.employee_id)
    if e is None or e.location_id != p.location_id:
        raise Forbidden("Clock in before taking orders or payments", code="clock_in_required")
    if open_break(e) is not None:
        raise Forbidden("You are on a break; end it to take orders or payments", code="on_break")


# ---------- tips ----------
def _tip_credit(db: Session, location_id: uuid.UUID, start: datetime, end: datetime) -> list[dict]:
    """Each successful payment's remaining tip, credited to the order's server (else whoever took it)."""
    rows = db.execute(select(Payment, Order.server_employee_id).join(Order, Order.id == Payment.order_id).where(
        Payment.location_id == location_id, Payment.state == PaymentState.SUCCEEDED, Payment.tip_cents > 0,
        Payment.succeeded_at >= start, Payment.succeeded_at < end)).all()
    out = []
    for p, server in rows:
        tip = p.tip_cents - max(p.refunded_cents - p.amount_cents, 0)
        if tip > 0:
            out.append({"employee_id": server or p.employee_id, "cents": tip, "at": p.succeeded_at,
                        "cash": p.method == PaymentMethod.CASH})
    return out


def _largest_remainder(total: int, weights: dict) -> dict:
    s = sum(weights.values())
    if s <= 0:
        return {}
    raw = {k: total * w / s for k, w in weights.items()}
    base = {k: int(v) for k, v in raw.items()}
    left = total - sum(base.values())
    for k in sorted(raw, key=lambda k: (raw[k] - base[k], str(k)), reverse=True)[:left]:
        base[k] += 1
    return base


def tip_report(db: Session, location: Location, start_day: date, end_day: date) -> dict:
    s = settings(db, location.id)
    tz = ZoneInfo(location.timezone)
    start, end = local_bounds(location.timezone, start_day, end_day)
    credits = _tip_credit(db, location.id, start, end)
    entries = db.scalars(select(TimeEntry).where(TimeEntry.location_id == location.id,
                                                 TimeEntry.clock_in_at >= start, TimeEntry.clock_in_at < end)).all()
    per: dict = defaultdict(lambda: {"hours": 0.0, "card_tips_cents": 0, "cash_tips_cents": 0, "declared_cash_cents": 0,
                                     "pool_in_cents": 0, "pool_out_cents": 0})
    hours_by_day: dict = defaultdict(lambda: defaultdict(float))
    weights = {str(k): float(v) for k, v in (s.tip_role_weights or {}).items()}
    for e in entries:
        h = worked_seconds(e) / 3600
        per[e.employee_id]["hours"] += h
        per[e.employee_id]["declared_cash_cents"] += e.declared_cash_tips_cents
        w = weights.get(str(e.role_id), 1.0)
        if w > 0:
            hours_by_day[e.clock_in_at.astimezone(tz).date()][e.employee_id] += h * w
    unassigned = 0
    pool_by_day: dict = defaultdict(int)
    for c in credits:
        if c["employee_id"] is None:
            unassigned += c["cents"]
        else:
            per[c["employee_id"]]["cash_tips_cents" if c["cash"] else "card_tips_cents"] += c["cents"]
        if s.tip_pooling:
            pool_by_day[c["at"].astimezone(tz).date()] += c["cents"]
    days = []
    if s.tip_pooling:
        for c in credits:  # pooled tips leave their earner...
            day = c["at"].astimezone(tz).date()
            if c["employee_id"] is not None and hours_by_day.get(day):
                per[c["employee_id"]]["pool_out_cents"] += c["cents"]
        for day, total in sorted(pool_by_day.items()):  # ...and are shared by hours × role weight that day
            weights_day = hours_by_day.get(day)
            if not weights_day:
                days.append({"date": day.isoformat(), "pool_cents": total, "shared": False})
                continue
            alloc = _largest_remainder(total, weights_day)
            for emp, share in alloc.items():
                per[emp]["pool_in_cents"] += share
            days.append({"date": day.isoformat(), "pool_cents": total, "shared": True})
        unassigned = sum(c["cents"] for c in credits if c["employee_id"] is None
                         and not hours_by_day.get(c["at"].astimezone(tz).date()))
    emps = {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(list(per))))} if per else {}
    rows = []
    for emp_id, v in per.items():
        earned = v["card_tips_cents"] + v["cash_tips_cents"]
        payable = earned - v["pool_out_cents"] + v["pool_in_cents"] if s.tip_pooling else earned
        rows.append({"employee_id": emp_id, "name": emp_name(emps.get(emp_id)), "hours": round(v["hours"], 2),
                     **{k: v[k] for k in ("card_tips_cents", "cash_tips_cents", "declared_cash_cents",
                                          "pool_in_cents", "pool_out_cents")},
                     "tips_payable_cents": payable})
    rows.sort(key=lambda r: r["name"])
    return {"location_id": location.id, "start": start_day, "end": end_day, "pooling": s.tip_pooling,
            "total_tips_cents": sum(c["cents"] for c in credits), "unassigned_cents": unassigned,
            "employees": rows, "days": days}


# ---------- performance ----------
def performance(db: Session, location: Location, start_day: date, end_day: date) -> list[dict]:
    """Per employee, over business days ``start_day`` up to (not including) ``end_day``: a sale counts on the
    business day it closed in (Phase 7b), the same rule as the analytics reports."""
    from app.modules.analytics.business_day import Hours

    start, end = Hours.of(location).bounds(start_day, end_day - timedelta(days=1))
    sales = db.execute(select(
        Order.server_employee_id, func.count(), func.coalesce(func.sum(Order.subtotal_cents - Order.discount_cents), 0),
        func.coalesce(func.sum(Order.discount_cents), 0), func.coalesce(func.sum(Order.guest_count), 0),
    ).where(Order.location_id == location.id, Order.status == OrderStatus.CLOSED,
            Order.server_employee_id.is_not(None), Order.closed_at >= start, Order.closed_at < end)
        .group_by(Order.server_employee_id)).all()
    items = dict(db.execute(select(Order.server_employee_id, func.coalesce(func.sum(OrderItem.quantity), 0)).join(
        OrderItem, OrderItem.order_id == Order.id).where(
        Order.location_id == location.id, Order.status == OrderStatus.CLOSED,
        OrderItem.status != OrderItemStatus.VOIDED, Order.closed_at >= start, Order.closed_at < end)
        .group_by(Order.server_employee_id)).all())
    voids = dict(db.execute(select(OrderItem.voided_by_employee_id, func.count()).join(
        Order, Order.id == OrderItem.order_id).where(
        Order.location_id == location.id, OrderItem.status == OrderItemStatus.VOIDED,
        OrderItem.voided_at >= start, OrderItem.voided_at < end).group_by(OrderItem.voided_by_employee_id)).all())
    tips = defaultdict(int)
    for c in _tip_credit(db, location.id, start, end):
        if c["employee_id"]:
            tips[c["employee_id"]] += c["cents"]
    hours = defaultdict(float)
    for e in db.scalars(select(TimeEntry).where(TimeEntry.location_id == location.id, TimeEntry.clock_in_at >= start,
                                                TimeEntry.clock_in_at < end)):
        hours[e.employee_id] += worked_seconds(e) / 3600
    ids = {r[0] for r in sales} | set(hours) | {k for k in voids if k} | set(tips)
    emps = {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(ids)))} if ids else {}
    by_sales = {r[0]: r for r in sales}
    out = []
    for emp_id in ids:
        r = by_sales.get(emp_id)
        n, net, disc, guests = (r[1], int(r[2]), int(r[3]), int(r[4])) if r else (0, 0, 0, 0)
        h = hours.get(emp_id, 0.0)
        e = emps.get(emp_id)
        out.append({"employee_id": emp_id, "name": emp_name(e), "orders": n, "net_sales_cents": net,
                    "average_check_cents": net // n if n else 0, "guests": guests,
                    "items_sold": int(items.get(emp_id, 0)), "discounts_cents": disc,
                    "voids": int(voids.get(emp_id, 0)), "tips_cents": tips.get(emp_id, 0), "hours": round(h, 2),
                    "sales_per_hour_cents": int(net / h) if h >= 0.25 else None,
                    "labour_cost_cents": int(h * e.hourly_rate_cents) if e and e.hourly_rate_cents else None})
    out.sort(key=lambda r: -r["net_sales_cents"])
    return out


# ---------- cash drawers ----------
def open_session(db: Session, device_id: uuid.UUID, *, lock: bool = False) -> CashDrawerSession | None:
    q = select(CashDrawerSession).where(CashDrawerSession.device_id == device_id,
                                        CashDrawerSession.status == DrawerStatus.OPEN)
    if lock:
        q = q.with_for_update()
    return db.scalar(q)


def expected_cents(session: CashDrawerSession) -> int:
    return session.opening_float_cents + sum(m.amount_cents for m in session.movements)


def summary(session: CashDrawerSession) -> dict:
    by = defaultdict(int)
    for m in session.movements:
        by[m.kind.value] += m.amount_cents
    return {k.value: by.get(k.value, 0) for k in DrawerMovementKind}


def open_drawer(ctx: Ctx, float_cents: int) -> CashDrawerSession:
    p = ctx.principal
    if open_session(ctx.db, p.device_id, lock=True) is not None:
        raise Conflict("This till's drawer is already open", code="drawer_open")
    dev = ctx.db.get(Device, p.device_id)
    s = CashDrawerSession(location_id=p.location_id, device_id=p.device_id, device_name=dev.name,
                          opened_by_employee_id=p.employee_id, opened_at=utcnow(), opening_float_cents=float_cents,
                          status=DrawerStatus.OPEN)
    ctx.db.add(s)
    ctx.db.flush()
    return s


def add_movement(db: Session, session: CashDrawerSession, kind: DrawerMovementKind, amount: int, *,
                 reason: str | None = None, employee_id: uuid.UUID | None = None,
                 approved_by: uuid.UUID | None = None, payment_id: uuid.UUID | None = None,
                 refund_id: uuid.UUID | None = None) -> CashDrawerMovement:
    m = CashDrawerMovement(session_id=session.id, kind=kind, amount_cents=amount, reason=reason,
                           employee_id=employee_id, approved_by_employee_id=approved_by, payment_id=payment_id,
                           refund_id=refund_id, created_at=utcnow())
    db.add(m)
    session.movements.append(m)
    return m


def check_cash_allowed(ctx: Ctx, location_id: uuid.UUID) -> None:
    """Called before a POS cash payment or refund: some locations require an open drawer on this till."""
    p = ctx.principal
    if p.scope != "pos" or p.device_id is None:
        return
    s = ctx.db.get(StaffSettings, location_id)
    if s is not None and s.require_cash_drawer and open_session(ctx.db, p.device_id) is None:
        raise Conflict("Open the cash drawer on this till before taking cash", code="drawer_closed")


def record_cash_payment(db: Session, payment: Payment) -> None:
    if payment.device_id is None or payment.method != PaymentMethod.CASH:
        return
    s = open_session(db, payment.device_id, lock=True)
    if s is not None and payment.cash_cents:
        add_movement(db, s, DrawerMovementKind.CASH_SALE, payment.cash_cents, employee_id=payment.employee_id,
                     payment_id=payment.id)


def record_cash_refund(db: Session, refund: Refund, device_id: uuid.UUID | None, employee_id: uuid.UUID | None) -> None:
    if device_id is None:
        return
    s = open_session(db, device_id, lock=True)
    if s is not None and refund.amount_cents + refund.rounding_cents:
        add_movement(db, s, DrawerMovementKind.CASH_REFUND, -(refund.amount_cents + refund.rounding_cents),
                     employee_id=employee_id,
                     payment_id=refund.payment_id, refund_id=refund.id)


def close_drawer(db: Session, session: CashDrawerSession, counted: int, *, employee_id: uuid.UUID | None,
                 detail: dict | None, notes: str | None) -> CashDrawerSession:
    if session.status != DrawerStatus.OPEN:
        raise Conflict("This drawer is already closed", code="drawer_closed")
    session.expected_cents = expected_cents(session)
    session.counted_cents, session.over_short_cents = counted, counted - session.expected_cents
    session.status, session.closed_at, session.closed_by_employee_id = DrawerStatus.CLOSED, utcnow(), employee_id
    session.count_detail, session.notes = detail, notes
    return session


DENOMINATIONS = {"10000": 10000, "5000": 5000, "2000": 2000, "1000": 1000, "500": 500, "200": 200, "100": 100,
                 "25": 25, "10": 10, "5": 5, "rolls": 1}


def count_total(detail: dict) -> int:
    """Canadian denominations (cents → how many); "rolls" is a cents amount entered as is."""
    total = 0
    for k, n in detail.items():
        if k not in DENOMINATIONS or not isinstance(n, int) or n < 0 or n > 100000:
            raise AppError("Invalid count", code="invalid_count")
        total += DENOMINATIONS[k] * n
    return total
