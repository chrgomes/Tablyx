"""Truck stops (quick service part 2).

A location with ``truck_stops`` on sells from one stop at a time: stops at a location never overlap. The stop that
covers a moment is "current" then. While a stop runs:
* online ordering is open (stop windows replace the storefront's weekly hours, see ``windows``);
* pickup orders are collected at the stop's address;
* the stop's event menu, if it has one, replaces the location's menus (``menu_for``);
* new orders are tagged with the stop (``stamp``), for reports by stop.
"""
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.deps import Ctx, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.models import Location, Menu, Order, Restaurant, TruckStop

MAX_HOURS = 24  # one stop lasts at most a day
PLAN_DAYS = 60  # how far ahead stops can be entered
PUBLIC_DAYS = 7  # how far ahead customers see the schedule


def enabled(loc: Location) -> bool:
    return bool(loc.truck_stops)


def covering(db: Session, location_id: uuid.UUID, at: datetime) -> TruckStop | None:
    return db.scalar(select(TruckStop).where(TruckStop.location_id == location_id, TruckStop.starts_at <= at,
                                             TruckStop.ends_at > at).limit(1))


def current(db: Session, loc: Location, now: datetime | None = None) -> TruckStop | None:
    return covering(db, loc.id, now or utcnow()) if enabled(loc) else None


def upcoming(db: Session, location_id: uuid.UUID, now: datetime, days: int = PUBLIC_DAYS,
             limit: int = 20) -> list[TruckStop]:
    """Stops not yet over that start within ``days``, current one first."""
    return list(db.scalars(select(TruckStop).where(
        TruckStop.location_id == location_id, TruckStop.ends_at > now,
        TruckStop.starts_at < now + timedelta(days=days)).order_by(TruckStop.starts_at).limit(limit)))


def windows(db: Session, loc: Location, now: datetime, days: int) -> list[tuple[datetime, datetime]] | None:
    """Opening windows for online ordering: the stops, or None when the location keeps its weekly hours."""
    if not enabled(loc):
        return None
    return [(s.starts_at, s.ends_at) for s in upcoming(db, loc.id, now, days + 1, limit=200)]


def menu_for(db: Session, location_id: uuid.UUID, *, ahead: bool = False) -> uuid.UUID | None:
    """The event menu in use at the location: the current stop's, or with ``ahead`` (online ordering, which
    shows the menu of the stop customers order for) the next stop's when none is running. None: the usual menus."""
    loc = db.get(Location, location_id)
    if loc is None or not enabled(loc):
        return None
    now = utcnow()
    stop = covering(db, location_id, now)
    if stop is None and ahead:
        nxt = upcoming(db, location_id, now, limit=1)
        stop = nxt[0] if nxt else None
    if stop is None or stop.menu_id is None:
        return None
    menu = db.get(Menu, stop.menu_id)
    return menu.id if menu is not None and menu.is_active else None


def stamp(db: Session, order: Order, at: datetime | None = None) -> None:
    """Tag an order with the stop it was sold at (or, for a scheduled pickup, the stop it is collected at)."""
    loc = db.get(Location, order.location_id)
    if loc is not None and enabled(loc):
        stop = covering(db, loc.id, at or utcnow())
        order.truck_stop_id = stop.id if stop else None


def pickup_address(db: Session, order: Order, loc: Location) -> str:
    stop = db.get(TruckStop, order.truck_stop_id) if order.truck_stop_id else None
    if stop is not None:
        return ", ".join(x for x in (stop.place_name, stop.address) if x)
    return ", ".join(x for x in (loc.address_line1, loc.address_line2, loc.city, loc.province, loc.postal_code) if x)


def status_of(stop: TruckStop, now: datetime) -> str:
    return "upcoming" if stop.starts_at > now else "current" if stop.ends_at > now else "ended"


def out(db: Session, stop: TruckStop, now: datetime | None = None, *, with_orders: bool = False) -> dict:
    now = now or utcnow()
    menu = db.get(Menu, stop.menu_id) if stop.menu_id else None
    d = {"id": stop.id, "location_id": stop.location_id, "place_name": stop.place_name, "address": stop.address,
         "notes": stop.notes, "starts_at": stop.starts_at, "ends_at": stop.ends_at, "menu_id": stop.menu_id,
         "menu_name": menu.name if menu else None, "status": status_of(stop, now)}
    if with_orders:
        d["orders"] = db.scalar(select(func.count()).select_from(Order).where(Order.truck_stop_id == stop.id)) or 0
    return d


def public_out(stop: TruckStop) -> dict:
    return {"place_name": stop.place_name, "address": stop.address, "notes": stop.notes, "starts_at": stop.starts_at,
            "ends_at": stop.ends_at}


def event_menus(db: Session, loc: Location) -> list[dict]:
    return [{"id": m.id, "name": m.name} for m in db.scalars(
        select(Menu).where(Menu.restaurant_id == loc.restaurant_id, Menu.is_active.is_(True))
        .order_by(Menu.sort_order, Menu.name))]


# ---------- changes ----------
def _location(ctx: Ctx, location_id: uuid.UUID, *, lock: bool = True) -> Location:
    ctx.principal.require_location(location_id)
    q = select(Location).where(Location.id == location_id)
    loc = ctx.db.scalar(q.with_for_update() if lock else q)  # one change at a time per location: no overlaps
    if loc is None:
        raise NotFound("Location not found", code="location_not_found")
    if not enabled(loc):
        raise AppError("Truck stops are turned off for this location", code="stops_off")
    return loc


def _get(ctx: Ctx, stop_id: uuid.UUID) -> tuple[TruckStop, Location]:
    stop = ctx.db.get(TruckStop, stop_id)
    if stop is None:
        raise NotFound("Stop not found", code="stop_not_found")
    return stop, _location(ctx, stop.location_id)


def _check(ctx: Ctx, loc: Location, starts: datetime, ends: datetime, menu_id: uuid.UUID | None,
           skip: uuid.UUID | None = None) -> None:
    now = utcnow()
    if ends <= starts:
        raise AppError("A stop must end after it starts", code="stop_window")
    if ends - starts > timedelta(hours=MAX_HOURS):
        raise AppError(f"A stop can last at most {MAX_HOURS} hours", code="stop_too_long")
    if ends <= now:
        raise AppError("That stop is already over", code="stop_in_past")
    if starts > now + timedelta(days=PLAN_DAYS):
        raise AppError(f"Stops can be planned up to {PLAN_DAYS} days ahead", code="stop_too_far")
    clash = ctx.db.scalar(select(TruckStop).where(
        TruckStop.location_id == loc.id, TruckStop.starts_at < ends, TruckStop.ends_at > starts,
        *([TruckStop.id != skip] if skip else [])).limit(1))
    if clash is not None:
        raise Conflict(f"This overlaps the stop at {clash.place_name}", code="stop_overlap",
                       details={"stop_id": str(clash.id)})
    if menu_id is not None:
        menu = ctx.db.get(Menu, menu_id)
        rest = ctx.db.get(Restaurant, loc.restaurant_id)
        if menu is None or rest is None or menu.restaurant_id != rest.id or not menu.is_active:
            raise AppError("Choose an active menu of this business", code="invalid_menu")


def _aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise AppError("Times need a time zone", code="validation_error")
    return dt.replace(second=0, microsecond=0)


def create(ctx: Ctx, location_id: uuid.UUID, body) -> TruckStop:  # noqa: ANN001
    loc = _location(ctx, location_id)
    starts, ends = _aware(body.starts_at), _aware(body.ends_at)
    _check(ctx, loc, starts, ends, body.menu_id)
    stop = TruckStop(location_id=loc.id, place_name=body.place_name.strip(), address=(body.address or "").strip() or None,
                     notes=(body.notes or "").strip() or None, starts_at=starts, ends_at=ends, menu_id=body.menu_id,
                     created_by_employee_id=ctx.principal.employee_id)
    ctx.db.add(stop)
    ctx.db.flush()
    audit(ctx, "stop.created", entity_type="truck_stop", entity_id=stop.id, location_id=loc.id,
          data={"place": stop.place_name, "starts_at": starts.isoformat(), "ends_at": ends.isoformat()})
    return stop


def update(ctx: Ctx, stop_id: uuid.UUID, body) -> TruckStop:  # noqa: ANN001
    stop, loc = _get(ctx, stop_id)
    now = utcnow()
    if stop.ends_at <= now:
        raise AppError("This stop is over and can no longer be changed", code="stop_over")
    data = body.model_dump(exclude_unset=True)
    starts = _aware(data["starts_at"]) if data.get("starts_at") else stop.starts_at
    ends = _aware(data["ends_at"]) if data.get("ends_at") else stop.ends_at
    if starts != stop.starts_at and stop.starts_at <= now:
        raise AppError("This stop has started; only its end time can move", code="stop_started")
    menu_id = data["menu_id"] if "menu_id" in data else stop.menu_id
    _check(ctx, loc, starts, ends, menu_id, skip=stop.id)
    for k in ("place_name", "address", "notes"):
        if k in data:
            v = (data[k] or "").strip() or None
            if k == "place_name" and not v:
                raise AppError("A stop needs a place name", code="validation_error")
            setattr(stop, k, v)
    stop.starts_at, stop.ends_at, stop.menu_id = starts, ends, menu_id
    audit(ctx, "stop.updated", entity_type="truck_stop", entity_id=stop.id, location_id=loc.id,
          data={k: (v.isoformat() if isinstance(v, datetime) else str(v) if v is not None else None)
                for k, v in data.items()})
    return stop


def start_now(ctx: Ctx, body) -> TruckStop:  # noqa: ANN001
    """From the POS: we're selling here from now on."""
    loc = _location(ctx, ctx.principal.location_id)
    now = utcnow()  # exact: a stop ended a moment ago does not overlap the new one
    running = covering(ctx.db, loc.id, now)
    if running is not None and running.id != body.stop_id:
        raise Conflict(f"The stop at {running.place_name} is still running; end it first", code="stop_running")
    if body.stop_id is not None:
        stop = ctx.db.get(TruckStop, body.stop_id)
        if stop is None or stop.location_id != loc.id:
            raise NotFound("Stop not found", code="stop_not_found")
        if stop.ends_at <= now:
            raise AppError("That stop is over", code="stop_over")
        ends = _aware(body.ends_at) if body.ends_at else stop.ends_at
        _check(ctx, loc, min(now, stop.starts_at), ends, stop.menu_id, skip=stop.id)
        stop.starts_at, stop.ends_at = min(now, stop.starts_at), ends
        audit(ctx, "stop.started", entity_type="truck_stop", entity_id=stop.id, location_id=loc.id,
              data={"place": stop.place_name, "ends_at": ends.isoformat(), "early": True})
        return stop
    if not body.place_name or body.ends_at is None:
        raise AppError("Say where you are and until when", code="validation_error")
    ends = _aware(body.ends_at)
    _check(ctx, loc, now, ends, body.menu_id)
    stop = TruckStop(location_id=loc.id, place_name=body.place_name.strip(), address=(body.address or "").strip() or None,
                     notes=(body.notes or "").strip() or None, starts_at=now, ends_at=ends, menu_id=body.menu_id,
                     created_by_employee_id=ctx.principal.employee_id)
    ctx.db.add(stop)
    ctx.db.flush()
    audit(ctx, "stop.started", entity_type="truck_stop", entity_id=stop.id, location_id=loc.id,
          data={"place": stop.place_name, "ends_at": ends.isoformat()})
    return stop


def end(ctx: Ctx, stop: TruckStop, loc: Location) -> TruckStop:
    now = utcnow()
    if stop.starts_at > now:
        raise AppError("This stop has not started; delete it instead", code="stop_not_started")
    if stop.ends_at <= now:
        raise AppError("This stop is already over", code="stop_over")
    stop.ends_at = now if now > stop.starts_at else stop.starts_at + timedelta(seconds=1)
    audit(ctx, "stop.ended", entity_type="truck_stop", entity_id=stop.id, location_id=loc.id,
          data={"place": stop.place_name, "ended_at": stop.ends_at.isoformat()})
    return stop


def end_current(ctx: Ctx) -> TruckStop:
    loc = _location(ctx, ctx.principal.location_id)
    stop = covering(ctx.db, loc.id, utcnow())
    if stop is None:
        raise AppError("No stop is running", code="no_stop")
    return end(ctx, stop, loc)


def delete(ctx: Ctx, stop_id: uuid.UUID) -> None:
    stop, loc = _get(ctx, stop_id)
    if stop.starts_at <= utcnow():
        raise AppError("This stop has started; end it instead", code="stop_started")
    if ctx.db.scalar(select(func.count()).select_from(Order).where(Order.truck_stop_id == stop.id)):
        raise Conflict("Orders are booked for this stop; move its times instead", code="stop_has_orders")
    audit(ctx, "stop.deleted", entity_type="truck_stop", entity_id=stop.id, location_id=loc.id,
          data={"place": stop.place_name, "starts_at": stop.starts_at.isoformat()})
    ctx.db.delete(stop)


def listing(ctx: Ctx, location_id: uuid.UUID, start: datetime | None, end_: datetime | None) -> list[dict]:
    ctx.principal.require_location(location_id)
    if ctx.db.get(Location, location_id) is None:  # another business's location (row-level security hides it)
        raise NotFound("Location not found", code="location_not_found")
    now = utcnow()
    start = start or now - timedelta(days=14)
    end_ = end_ or now + timedelta(days=PLAN_DAYS)
    stops = ctx.db.scalars(select(TruckStop).where(
        TruckStop.location_id == location_id, TruckStop.ends_at > start, TruckStop.starts_at < end_)
        .order_by(TruckStop.starts_at)).all()
    return [out(ctx.db, s, now, with_orders=True) for s in stops]


def pos_view(ctx: Ctx) -> dict:
    loc = ctx.db.get(Location, ctx.principal.location_id)
    now = utcnow()
    if loc is None or not enabled(loc):
        return {"enabled": False, "current": None, "upcoming": [], "menus": []}
    stops = upcoming(ctx.db, loc.id, now, days=2, limit=10)
    cur = next((s for s in stops if s.starts_at <= now), None)
    return {"enabled": True, "current": out(ctx.db, cur, now, with_orders=True) if cur else None,
            "upcoming": [out(ctx.db, s, now) for s in stops if s is not cur],
            "menus": event_menus(ctx.db, loc)}
