"""Staff time, tips, performance and cash drawers.

POS (PIN session on a terminal): clock in/out, breaks, the till's cash drawer (open, pay in/out, blind count).
Back office: staff settings per location, timesheets (with edits recorded), the schedule, the tip report with
optional pooling, sales performance per employee, and cash drawer history with over/short per employee."""
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.core.audit import audit
from app.core.deps import Ctx, require, require_pos, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.core.permissions import P
from app.models import CashDrawerSession, Employee, Location, Shift, StaffSettings, TimeBreak, TimeEntry
from app.models.enums import DrawerMovementKind, DrawerStatus
from app.modules.common import get_or_404
from app.modules.kitchen.realtime import notify as live
from app.modules.orders import service as orders
from app.modules.staff import service as svc
from app.modules.staff.schemas import (
    BreakIn,
    ClockOutIn,
    ClockStatusOut,
    DrawerCashIn,
    DrawerCloseIn,
    DrawerMovementOut,
    DrawerOpenIn,
    DrawerOut,
    OverShortRow,
    PerformanceRow,
    PublishIn,
    ShiftIn,
    ShiftOut,
    StaffSettingsIn,
    StaffSettingsOut,
    TimeEntryIn,
    TimeEntryOut,
    TimeEntryPatch,
    TimesheetOut,
    TimesheetRow,
    TipReportOut,
)

router = APIRouter(tags=["staff"])
manage = require(P.STAFF_MANAGE)
POS = require_pos(P.POS_ACCESS)
DRAWER = require_pos(P.POS_ACCESS, P.CASH_DRAWER)


def _location(ctx: Ctx, location_id: uuid.UUID) -> Location:
    ctx.principal.require_location(location_id)
    return get_or_404(ctx.db, Location, location_id, "Location")


def _names(ctx: Ctx, ids) -> dict:  # noqa: ANN001
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {e.id: svc.emp_name(e) for e in ctx.db.scalars(select(Employee).where(Employee.id.in_(ids)))}


def _entry_out(ctx: Ctx, e: TimeEntry, names: dict | None = None) -> TimeEntryOut:
    names = names if names is not None else _names(ctx, {e.employee_id})
    s = svc.settings(ctx.db, e.location_id)
    overlong = e.clock_out_at is None and utcnow() - e.clock_in_at > timedelta(hours=s.max_shift_hours)
    return TimeEntryOut.model_validate(e).model_copy(update={
        "employee_name": names.get(e.employee_id, ""), "worked_minutes": svc.worked_seconds(e) // 60,
        "overlong": overlong})


def _period(ctx: Ctx, loc: Location, start: date | None, end: date | None) -> tuple[date, date]:
    if start and end:
        if end <= start or (end - start).days > 92:
            raise AppError("Choose a period of up to 92 days", code="invalid_period")
        return start, end
    today = utcnow().astimezone(ZoneInfo(loc.timezone)).date()
    return svc.pay_period(svc.settings(ctx.db, loc.id), today)


# ======================= settings =======================
@router.get("/locations/{location_id}/staff-settings", response_model=StaffSettingsOut)
def get_settings(location_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    _location(ctx, location_id)
    s = svc.settings(ctx.db, location_id)
    return StaffSettingsOut.model_validate(s).model_copy(update={"location_id": location_id})


@router.put("/locations/{location_id}/staff-settings", response_model=StaffSettingsOut)
def put_settings(location_id: uuid.UUID, body: StaffSettingsIn, ctx: Ctx = Depends(manage)):
    _location(ctx, location_id)
    s = ctx.db.get(StaffSettings, location_id)
    if s is None:
        s = StaffSettings(location_id=location_id)
        ctx.db.add(s)
    data = body.model_dump()
    data["pay_period_anchor"] = body.pay_period_anchor.isoformat()
    for k, v in data.items():
        setattr(s, k, v)
    audit(ctx, "staff.settings_updated", location_id=location_id, data={
        "require_clock_in": body.require_clock_in, "require_cash_drawer": body.require_cash_drawer,
        "tip_pooling": body.tip_pooling})
    ctx.db.flush()
    live(ctx.db, location_id, "config")
    ctx.db.commit()
    return StaffSettingsOut.model_validate(s).model_copy(update={"location_id": location_id})


# ======================= POS: time clock =======================
def _status(ctx: Ctx) -> ClockStatusOut:
    p = ctx.principal
    e = svc.open_entry(ctx.db, p.employee_id)
    s = ctx.db.get(StaffSettings, p.location_id)
    nxt = ctx.db.scalar(select(Shift).where(Shift.employee_id == p.employee_id, Shift.location_id == p.location_id,
                                            Shift.published.is_(True), Shift.ends_at > utcnow())
                        .order_by(Shift.starts_at).limit(1))
    return ClockStatusOut(
        clocked_in=e is not None and e.location_id == p.location_id, entry=_entry_out(ctx, e) if e else None,
        on_break=bool(e and svc.open_break(e)), elsewhere=bool(e and e.location_id != p.location_id),
        required=bool(s and s.require_clock_in), next_shift=ShiftOut.model_validate(nxt) if nxt else None)


@router.get("/pos/clock", response_model=ClockStatusOut)
def clock_status(ctx: Ctx = Depends(POS)):
    return _status(ctx)


@router.post("/pos/clock/in", response_model=ClockStatusOut)
def clock_in(ctx: Ctx = Depends(POS)):
    e = svc.clock_in(ctx)
    audit(ctx, "timeclock.clock_in", entity_type="time_entry", entity_id=e.id)
    ctx.db.commit()
    return _status(ctx)


@router.post("/pos/clock/out", response_model=ClockStatusOut)
def clock_out(body: ClockOutIn | None = None, ctx: Ctx = Depends(POS)):
    e = svc.clock_out(ctx, body.declared_cash_tips_cents if body else 0)
    audit(ctx, "timeclock.clock_out", entity_type="time_entry", entity_id=e.id,
          data={"worked_minutes": svc.worked_seconds(e) // 60,
                "declared_cash_tips_cents": e.declared_cash_tips_cents})
    ctx.db.commit()
    return _status(ctx)


@router.post("/pos/clock/break/start", response_model=ClockStatusOut)
def break_start(body: BreakIn | None = None, ctx: Ctx = Depends(POS)):
    e = svc.start_break(ctx, bool(body and body.paid))
    audit(ctx, "timeclock.break_start", entity_type="time_entry", entity_id=e.id)
    ctx.db.commit()
    return _status(ctx)


@router.post("/pos/clock/break/end", response_model=ClockStatusOut)
def break_end(ctx: Ctx = Depends(POS)):
    e = svc.end_break(ctx)
    audit(ctx, "timeclock.break_end", entity_type="time_entry", entity_id=e.id)
    ctx.db.commit()
    return _status(ctx)


@router.get("/pos/shifts", response_model=list[ShiftOut])
def my_shifts(ctx: Ctx = Depends(POS)):
    """The signed-in employee's published shifts for the next two weeks."""
    now = utcnow()
    return ctx.db.scalars(select(Shift).where(
        Shift.employee_id == ctx.principal.employee_id, Shift.published.is_(True), Shift.ends_at > now,
        Shift.starts_at < now + timedelta(days=14)).order_by(Shift.starts_at)).all()


# ======================= timesheets =======================
@router.get("/staff/timesheets", response_model=TimesheetOut)
def timesheets(location_id: uuid.UUID, start: date | None = None, end: date | None = None,
               employee_id: uuid.UUID | None = None, ctx: Ctx = Depends(manage)):
    loc = _location(ctx, location_id)
    d0, d1 = _period(ctx, loc, start, end)
    t0, t1 = svc.local_bounds(loc.timezone, d0, d1)
    q = select(TimeEntry).where(TimeEntry.location_id == location_id, TimeEntry.clock_in_at >= t0,
                                TimeEntry.clock_in_at < t1)
    sq = select(Shift).where(Shift.location_id == location_id, Shift.starts_at >= t0, Shift.starts_at < t1)
    if employee_id:
        q, sq = q.where(TimeEntry.employee_id == employee_id), sq.where(Shift.employee_id == employee_id)
    entries = ctx.db.scalars(q.order_by(TimeEntry.clock_in_at)).all()
    shifts = ctx.db.scalars(sq).all()
    emp_ids = {e.employee_id for e in entries} | {s.employee_id for s in shifts}
    emps = {e.id: e for e in ctx.db.scalars(select(Employee).where(Employee.id.in_(emp_ids)))} if emp_ids else {}
    names = {k: svc.emp_name(v) for k, v in emps.items()}
    rows = []
    for emp_id in emp_ids:
        es = [e for e in entries if e.employee_id == emp_id]
        hours = sum(svc.worked_seconds(e) for e in es) / 3600
        sched = sum((s.ends_at - s.starts_at).total_seconds() for s in shifts if s.employee_id == emp_id) / 3600
        emp = emps.get(emp_id)
        rows.append(TimesheetRow(
            employee_id=emp_id, name=names.get(emp_id, ""), role=emp.role.name if emp else None, entries=len(es),
            hours=round(hours, 2), scheduled_hours=round(sched, 2),
            open_entries=sum(1 for e in es if e.clock_out_at is None),
            labour_cost_cents=int(hours * emp.hourly_rate_cents) if emp and emp.hourly_rate_cents else None))
    rows.sort(key=lambda r: r.name)
    return TimesheetOut(start=d0, end=d1, rows=rows, entries=[_entry_out(ctx, e, names) for e in entries])


def _employee_at(ctx: Ctx, employee_id: uuid.UUID, location_id: uuid.UUID) -> Employee:
    emp = get_or_404(ctx.db, Employee, employee_id, "Employee")
    if not (emp.role.all_locations or location_id in emp.location_ids):
        raise AppError("This employee does not work at that location", code="employee_location")
    return emp


@router.post("/staff/time-entries", response_model=TimeEntryOut, status_code=201)
def add_entry(body: TimeEntryIn, ctx: Ctx = Depends(manage)):
    """A manager records a shift that was not clocked (forgotten clock-in)."""
    _location(ctx, body.location_id)
    emp = _employee_at(ctx, body.employee_id, body.location_id)
    if body.clock_out_at is None and svc.open_entry(ctx.db, emp.id) is not None:
        raise Conflict("This employee is already clocked in", code="already_clocked_in")
    e = TimeEntry(employee_id=emp.id, location_id=body.location_id, role_id=emp.role_id, role_name=emp.role.name,
                  clock_in_at=body.clock_in_at, clock_out_at=body.clock_out_at,
                  declared_cash_tips_cents=body.declared_cash_tips_cents, note=body.note,
                  edited_by_employee_id=ctx.principal.employee_id, edited_at=utcnow())
    if body.unpaid_break_minutes:
        e.breaks.append(TimeBreak(started_at=body.clock_in_at,
                                  ended_at=body.clock_in_at + timedelta(minutes=body.unpaid_break_minutes),
                                  paid=False))
    ctx.db.add(e)
    ctx.db.flush()
    audit(ctx, "timeclock.entry_added", entity_type="time_entry", entity_id=e.id, location_id=body.location_id,
          data={"employee_id": str(emp.id), "clock_in_at": body.clock_in_at.isoformat(),
                "clock_out_at": body.clock_out_at.isoformat() if body.clock_out_at else None})
    ctx.db.commit()
    return _entry_out(ctx, e)


def _entry(ctx: Ctx, entry_id: uuid.UUID) -> TimeEntry:
    e = get_or_404(ctx.db, TimeEntry, entry_id, "Time entry")
    if not ctx.principal.can_access_location(e.location_id):
        raise NotFound("Time entry not found")
    return e


@router.patch("/staff/time-entries/{entry_id}", response_model=TimeEntryOut)
def edit_entry(entry_id: uuid.UUID, body: TimeEntryPatch, ctx: Ctx = Depends(manage)):
    """Correct clock times (e.g. a forgotten clock-out). Every edit is recorded in the audit log."""
    e = _entry(ctx, entry_id)
    fields = body.model_dump(exclude_unset=True)
    before = {"clock_in_at": e.clock_in_at.isoformat(),
              "clock_out_at": e.clock_out_at.isoformat() if e.clock_out_at else None}
    for k, v in fields.items():
        if k in ("clock_in_at", "declared_cash_tips_cents") and v is None:
            continue
        setattr(e, k, v)
    if e.clock_out_at is not None and e.clock_out_at <= e.clock_in_at:
        raise AppError("Clock-out must be after clock-in", code="invalid_times")
    if e.clock_out_at is not None:
        for b in e.breaks:
            if b.ended_at is None:
                b.ended_at = e.clock_out_at
    e.edited_by_employee_id, e.edited_at = ctx.principal.employee_id, utcnow()
    audit(ctx, "timeclock.entry_edited", entity_type="time_entry", entity_id=e.id, location_id=e.location_id,
          data={"before": before, "changes": {k: (v.isoformat() if isinstance(v, datetime) else v)
                                              for k, v in fields.items()}})
    ctx.db.commit()
    return _entry_out(ctx, e)


@router.delete("/staff/time-entries/{entry_id}", status_code=204)
def delete_entry(entry_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    e = _entry(ctx, entry_id)
    audit(ctx, "timeclock.entry_deleted", entity_type="time_entry", entity_id=e.id, location_id=e.location_id,
          data={"employee_id": str(e.employee_id), "clock_in_at": e.clock_in_at.isoformat()})
    ctx.db.delete(e)
    ctx.db.commit()


# ======================= schedule =======================
@router.get("/staff/shifts", response_model=list[ShiftOut])
def list_shifts(location_id: uuid.UUID, start: datetime, end: datetime, ctx: Ctx = Depends(manage)):
    _location(ctx, location_id)
    rows = ctx.db.scalars(select(Shift).where(Shift.location_id == location_id, Shift.starts_at < end,
                                              Shift.ends_at > start).order_by(Shift.starts_at)).all()
    names = _names(ctx, {s.employee_id for s in rows})
    return [ShiftOut.model_validate(s).model_copy(update={"employee_name": names.get(s.employee_id, "")})
            for s in rows]


def _check_overlap(ctx: Ctx, body: ShiftIn, exclude: uuid.UUID | None = None) -> None:
    q = select(func.count()).select_from(Shift).where(Shift.employee_id == body.employee_id,
                                                      Shift.starts_at < body.ends_at, Shift.ends_at > body.starts_at)
    if exclude:
        q = q.where(Shift.id != exclude)
    if ctx.db.scalar(q):
        raise Conflict("This employee already has a shift at that time", code="shift_overlap")


@router.post("/staff/shifts", response_model=ShiftOut, status_code=201)
def create_shift(body: ShiftIn, ctx: Ctx = Depends(manage)):
    _location(ctx, body.location_id)
    _employee_at(ctx, body.employee_id, body.location_id)
    _check_overlap(ctx, body)
    s = Shift(**body.model_dump())
    ctx.db.add(s)
    ctx.db.commit()
    return ShiftOut.model_validate(s).model_copy(update={"employee_name": _names(ctx, {s.employee_id}).get(
        s.employee_id, "")})


@router.patch("/staff/shifts/{shift_id}", response_model=ShiftOut)
def update_shift(shift_id: uuid.UUID, body: ShiftIn, ctx: Ctx = Depends(manage)):
    s = get_or_404(ctx.db, Shift, shift_id, "Shift")
    _location(ctx, s.location_id)
    _location(ctx, body.location_id)
    _employee_at(ctx, body.employee_id, body.location_id)
    _check_overlap(ctx, body, exclude=s.id)
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    ctx.db.commit()
    return ShiftOut.model_validate(s).model_copy(update={"employee_name": _names(ctx, {s.employee_id}).get(
        s.employee_id, "")})


@router.delete("/staff/shifts/{shift_id}", status_code=204)
def delete_shift(shift_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    s = get_or_404(ctx.db, Shift, shift_id, "Shift")
    _location(ctx, s.location_id)
    ctx.db.delete(s)
    ctx.db.commit()


@router.post("/staff/shifts/publish", response_model=list[ShiftOut])
def publish_shifts(body: PublishIn, ctx: Ctx = Depends(manage)):
    """Publish every draft shift in a range (employees then see them on the POS)."""
    _location(ctx, body.location_id)
    rows = ctx.db.scalars(select(Shift).where(Shift.location_id == body.location_id, Shift.starts_at >= body.start,
                                              Shift.starts_at < body.end)).all()
    for s in rows:
        s.published = True
    audit(ctx, "staff.schedule_published", location_id=body.location_id,
          data={"start": body.start.isoformat(), "end": body.end.isoformat(), "shifts": len(rows)})
    ctx.db.commit()
    return list_shifts(body.location_id, body.start, body.end, ctx)


# ======================= tips and performance =======================
@router.get("/staff/tips", response_model=TipReportOut)
def tips(location_id: uuid.UUID, start: date | None = None, end: date | None = None, ctx: Ctx = Depends(manage)):
    """Tips per employee for a pay period (default: the current one), with the pool split when pooling is on."""
    loc = _location(ctx, location_id)
    d0, d1 = _period(ctx, loc, start, end)
    return svc.tip_report(ctx.db, loc, d0, d1)


@router.get("/staff/performance", response_model=list[PerformanceRow])
def performance(location_id: uuid.UUID, start: date | None = None, end: date | None = None,
                ctx: Ctx = Depends(manage)):
    loc = _location(ctx, location_id)
    d0, d1 = _period(ctx, loc, start, end)
    return svc.performance(ctx.db, loc, d0, d1)


# ======================= cash drawers =======================
def _drawer_out(ctx: Ctx, s: CashDrawerSession, *, reveal: bool) -> DrawerOut:
    names = _names(ctx, {s.opened_by_employee_id, s.closed_by_employee_id} | {m.employee_id for m in s.movements})
    out = DrawerOut.model_validate(s).model_copy(update={
        "opened_by_name": names.get(s.opened_by_employee_id), "closed_by_name": names.get(s.closed_by_employee_id),
        "movements": [DrawerMovementOut.model_validate(m).model_copy(update={"employee_name": names.get(m.employee_id)})
                      for m in s.movements]})
    if s.status == DrawerStatus.CLOSED or reveal:
        out = out.model_copy(update={"expected_cents": s.expected_cents if s.status == DrawerStatus.CLOSED
                                     else svc.expected_cents(s), "totals": svc.summary(s)})
    else:  # blind count: staff see the activity, not the total they should have
        out = out.model_copy(update={"expected_cents": None, "over_short_cents": None})
    return out


@router.get("/pos/drawer", response_model=DrawerOut | None)
def current_drawer(ctx: Ctx = Depends(DRAWER)):
    s = svc.open_session(ctx.db, ctx.principal.device_id)
    return _drawer_out(ctx, s, reveal=ctx.principal.has(P.CASH_MANAGE)) if s else None


@router.post("/pos/drawer/open", response_model=DrawerOut, status_code=201)
def open_drawer(body: DrawerOpenIn, ctx: Ctx = Depends(DRAWER)):
    s = svc.open_drawer(ctx, body.opening_float_cents)
    audit(ctx, "cash_drawer.opened", entity_type="cash_drawer", entity_id=s.id,
          data={"opening_float_cents": body.opening_float_cents})
    ctx.db.commit()
    return _drawer_out(ctx, s, reveal=ctx.principal.has(P.CASH_MANAGE))


@router.post("/pos/drawer/cash", response_model=DrawerOut)
def drawer_cash(body: DrawerCashIn, ctx: Ctx = Depends(DRAWER)):
    """Pay in (float top-up) or pay out (petty cash, a supplier paid in cash, cash tips paid to staff).
    Money out needs a manager (or their PIN)."""
    if body.kind not in (DrawerMovementKind.PAY_IN, DrawerMovementKind.PAY_OUT, DrawerMovementKind.TIP_OUT):
        raise AppError("Choose pay in, pay out or tip out", code="invalid_kind")
    s = svc.open_session(ctx.db, ctx.principal.device_id, lock=True)
    if s is None:
        raise Conflict("Open the drawer first", code="drawer_closed")
    approver = None
    amount = body.amount_cents
    if body.kind != DrawerMovementKind.PAY_IN:
        approver = orders.authorize(ctx, P.CASH_MANAGE, body.approval, s.location_id)
        amount = -amount
    m = svc.add_movement(ctx.db, s, body.kind, amount, reason=body.reason, employee_id=ctx.principal.employee_id,
                         approved_by=approver)
    ctx.db.flush()
    audit(ctx, f"cash_drawer.{body.kind.value}", entity_type="cash_drawer", entity_id=s.id,
          data={"amount_cents": body.amount_cents, "reason": body.reason, "movement_id": str(m.id),
                "approved_by": str(approver) if approver else None})
    ctx.db.commit()
    return _drawer_out(ctx, s, reveal=ctx.principal.has(P.CASH_MANAGE))


def _close(ctx: Ctx, s: CashDrawerSession, body: DrawerCloseIn) -> DrawerOut:
    counted = svc.count_total(body.count_detail) if body.count_detail else body.counted_cents
    if body.count_detail and body.counted_cents is not None and body.counted_cents != counted:
        raise AppError("The count does not add up", code="count_mismatch")
    svc.close_drawer(ctx.db, s, counted, employee_id=ctx.principal.employee_id, detail=body.count_detail,
                     notes=body.notes)
    audit(ctx, "cash_drawer.closed", entity_type="cash_drawer", entity_id=s.id, location_id=s.location_id,
          data={"counted_cents": counted, "expected_cents": s.expected_cents, "over_short_cents": s.over_short_cents})
    ctx.db.commit()
    return _drawer_out(ctx, s, reveal=True)


@router.post("/pos/drawer/close", response_model=DrawerOut)
def close_drawer(body: DrawerCloseIn, ctx: Ctx = Depends(DRAWER)):
    """Blind count: the employee enters what they counted; expected cash and over/short are shown after."""
    s = svc.open_session(ctx.db, ctx.principal.device_id, lock=True)
    if s is None:
        raise Conflict("The drawer is not open", code="drawer_closed")
    return _close(ctx, s, body)


@router.get("/cash-drawers", response_model=list[DrawerOut])
def list_drawers(location_id: uuid.UUID, start: datetime | None = None, end: datetime | None = None,
                 status: DrawerStatus | None = None, limit: int = Query(default=100, ge=1, le=500),
                 ctx: Ctx = Depends(require(P.CASH_MANAGE))):
    _location(ctx, location_id)
    q = select(CashDrawerSession).where(CashDrawerSession.location_id == location_id)
    if start:
        q = q.where(CashDrawerSession.opened_at >= start)
    if end:
        q = q.where(CashDrawerSession.opened_at < end)
    if status:
        q = q.where(CashDrawerSession.status == status)
    return [_drawer_out(ctx, s, reveal=True)
            for s in ctx.db.scalars(q.order_by(CashDrawerSession.opened_at.desc()).limit(limit))]


@router.post("/cash-drawers/{session_id}/close", response_model=DrawerOut)
def manager_close(session_id: uuid.UUID, body: DrawerCloseIn, ctx: Ctx = Depends(require(P.CASH_MANAGE))):
    """Close a drawer left open on a till (from the back office)."""
    s = ctx.db.scalar(select(CashDrawerSession).where(CashDrawerSession.id == session_id).with_for_update())
    if s is None or not ctx.principal.can_access_location(s.location_id):
        raise NotFound("Cash drawer not found")
    return _close(ctx, s, body)


@router.get("/cash-drawers/over-short", response_model=list[OverShortRow])
def over_short(location_id: uuid.UUID, start: datetime, end: datetime, ctx: Ctx = Depends(require(P.CASH_MANAGE))):
    """Over/short per employee who closed (and counted) the drawer."""
    _location(ctx, location_id)
    rows = ctx.db.execute(select(CashDrawerSession.closed_by_employee_id, func.count(),
                                 func.coalesce(func.sum(CashDrawerSession.over_short_cents), 0)).where(
        CashDrawerSession.location_id == location_id, CashDrawerSession.status == DrawerStatus.CLOSED,
        CashDrawerSession.closed_at >= start, CashDrawerSession.closed_at < end)
        .group_by(CashDrawerSession.closed_by_employee_id)).all()
    names = _names(ctx, {r[0] for r in rows})
    return [OverShortRow(employee_id=e, name=names.get(e, "—"), sessions=n, over_short_cents=int(v))
            for e, n, v in rows]
