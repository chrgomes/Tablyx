"""Kitchen API: kitchen screens (KDS), the "Now ready" board, POS fulfillment actions,
admin set-up (stations, routing, printers) and kitchen performance reporting."""
import asyncio
import base64
import secrets
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Cookie, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import SessionLocal, get_db
from app.core.deps import Ctx, Principal, require, require_pos, utcnow
from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.core.permissions import P
from app.core.security import sha256_hex
from app.models import (
    Delivery, Device, KitchenPrinter, KitchenRoute, KitchenStation, KitchenTicket, Location, MenuCategory, Order,
    PrintJob, Product,
)
from app.models.enums import (
    DeviceRole, DeviceStatus, FulfillmentStatus, OrderChannel, OrderStatus, PrinterCommandSet, PrinterProtocol,
    PrintJobKind, PrintJobStatus,
)
from app.modules.auth.router import device_from_cookie
from app.modules.auth.service import now
from app.modules.common import apply_patch, get_or_404
from app.modules.kitchen import printing
from app.modules.kitchen import service as ks
from app.modules.kitchen.cloudprint import finish, next_job
from app.modules.kitchen.realtime import TOPICS, hub, notify
from app.modules.kitchen.schemas import (
    BoardEntry, BoardOut, BumpKeysIn, ExpoOrderOut, KdsConfigOut, KitchenSettingsIn, KitchenSettingsOut,
    PerformanceOut, PerfRow, PrinterIn, PrinterOut, PrinterPatch, PrinterSetupOut, PrintJobOut, PriorityIn,
    ReadyOrderOut, RelayJobOut, RelayPrinterOut, RelayResultIn, RelayStatusIn, RouteOut, RoutesIn, StationIn,
    StationOut, StationPatch, TakeoutBoardOut, TakeoutDeliveryOut, TakeoutOrderOut, TicketOut, UpcomingOrderOut,
)
from app.modules.orders import service as order_svc

router = APIRouter(tags=["kitchen"])
POLL_SECONDS = 3
STREAM_MAX_SECONDS = 600  # streams end periodically so a revoked device is noticed on reconnect


# ---------- device-authenticated contexts (kitchen screens and boards run unattended, no PIN) ----------
def _device_ctx(request: Request, db: Session, cookie: str | None, roles: tuple[DeviceRole, ...]) -> Ctx:
    device = device_from_cookie(db, cookie)
    if device.role not in roles:
        raise Forbidden("This screen is not registered for that use", code="wrong_device_role")
    from app.models import Tenant
    from app.models.enums import TenantStatus

    tenant = db.get(Tenant, device.tenant_id)
    if tenant is None or tenant.status in (TenantStatus.SUSPENDED, TenantStatus.CANCELLED):
        raise Forbidden("This account is suspended", code="tenant_suspended")
    ts = now()
    if device.last_seen_at is None or ts - device.last_seen_at > timedelta(minutes=1):
        device.last_seen_at = ts
    principal = Principal(tenant_id=device.tenant_id, employee_id=None, scope="device", permissions=frozenset(),
                          all_locations=False, location_ids=frozenset({device.location_id}),
                          location_id=device.location_id, device_id=device.id)
    from app.core.deps import client_ip

    return Ctx(db=db, principal=principal, ip=client_ip(request))


def kds_ctx(request: Request, db: Session = Depends(get_db), pos_device: str | None = Cookie(default=None)) -> Ctx:
    """Line kitchen displays, the expo screen and the takeout screen (both may also mark a station's part done)."""
    return _device_ctx(request, db, pos_device, (DeviceRole.KDS, DeviceRole.EXPO, DeviceRole.TAKEOUT))


def expo_ctx(request: Request, db: Session = Depends(get_db), pos_device: str | None = Cookie(default=None)) -> Ctx:
    """Expo only: whole orders and hand-off are kept off the line's screens."""
    return _device_ctx(request, db, pos_device, (DeviceRole.EXPO,))


def takeout_ctx(request: Request, db: Session = Depends(get_db), pos_device: str | None = Cookie(default=None)) -> Ctx:
    """Takeout screen only: pickup and delivery orders."""
    return _device_ctx(request, db, pos_device, (DeviceRole.TAKEOUT,))


def handoff_ctx(request: Request, db: Session = Depends(get_db), pos_device: str | None = Cookie(default=None)) -> Ctx:
    """Hand-off and rush: the expo screen (any order) or the takeout screen (its own orders)."""
    return _device_ctx(request, db, pos_device, (DeviceRole.EXPO, DeviceRole.TAKEOUT))


def board_ctx(request: Request, db: Session = Depends(get_db), pos_device: str | None = Cookie(default=None)) -> Ctx:
    return _device_ctx(request, db, pos_device, (DeviceRole.DISPLAY, DeviceRole.KDS, DeviceRole.EXPO,
                                                 DeviceRole.TAKEOUT))


def _settings_out(s) -> KitchenSettingsOut:  # noqa: ANN001
    return KitchenSettingsOut.model_validate(s)


# ---------- real-time stream (any registered terminal: POS, KDS, board) ----------
def _stream_device(cookie: str | None) -> uuid.UUID:
    with SessionLocal() as db:
        device = device_from_cookie(db, cookie)
        return device.location_id


@router.get("/events", response_class=StreamingResponse)
async def events(request: Request, pos_device: str | None = Cookie(default=None)):
    """Server-Sent Events for this terminal's location: ``kitchen`` (tickets changed) and ``orders``
    (an order's kitchen status changed). Messages carry no data; re-read the endpoints you show."""
    location_id = await run_in_threadpool(_stream_device, pos_device)
    queue = hub.subscribe(location_id)

    async def gen():  # noqa: ANN202
        try:
            yield "retry: 3000\nevent: hello\ndata: {}\n\n"
            loop = asyncio.get_running_loop()
            ends = loop.time() + STREAM_MAX_SECONDS
            while loop.time() < ends:
                try:
                    topic = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    if await request.is_disconnected():
                        return
                    yield ": ping\n\n"
                    continue
                pending = {topic}
                while not queue.empty():  # coalesce bursts
                    pending.add(queue.get_nowait())
                for t in TOPICS:
                    if t in pending:
                        yield f"event: {t}\ndata: {{}}\n\n"
        finally:
            hub.unsubscribe(location_id, queue)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ---------- kitchen screen (KDS) ----------
@router.get("/kds/config", response_model=KdsConfigOut)
def kds_config(ctx: Ctx = Depends(kds_ctx)):
    loc = ctx.db.get(Location, ctx.principal.location_id)
    device = ctx.db.get(Device, ctx.principal.device_id)
    out = KdsConfigOut(
        device_id=device.id, device_name=device.name, device_role=device.role, location_id=loc.id,
        location_name=loc.name,
        timezone=loc.timezone, stations=ks.stations(ctx.db, loc.id, active_only=True),
        settings=_settings_out(ks.settings_for(ctx.db, loc.id)), server_time=utcnow())
    ctx.db.commit()
    return out


@router.get("/kds/tickets", response_model=list[TicketOut])
def kds_tickets(view: str = Query(default="active", pattern="^(active|done)$"), station_id: uuid.UUID | None = None,
                ctx: Ctx = Depends(kds_ctx)):
    loc = ctx.principal.location_id
    out = (ks.active_tickets if view == "active" else ks.done_tickets)(ctx.db, loc, station_id)
    ctx.db.commit()  # last_seen_at
    return out


def _ticket_action(ctx: Ctx, ticket_id: uuid.UUID, action: str, fn, *args) -> KitchenTicket:  # noqa: ANN001
    t = ks.load_ticket(ctx.db, ticket_id, ctx.principal.location_id)
    fn(ctx.db, t, *args)
    audit(ctx, f"kitchen.ticket_{action}", entity_type="kitchen_ticket", entity_id=t.id,
          data={"order_number": t.order_number, "station": t.station_name})
    ctx.db.commit()
    return t


@router.post("/kds/tickets/{ticket_id}/start", response_model=TicketOut)
def kds_start(ticket_id: uuid.UUID, ctx: Ctx = Depends(kds_ctx)):
    t = ks.load_ticket(ctx.db, ticket_id, ctx.principal.location_id)
    ks.start(ctx.db, t)
    ctx.db.commit()
    return t


@router.post("/kds/tickets/{ticket_id}/items/{item_id}/toggle", response_model=TicketOut)
def kds_toggle_item(ticket_id: uuid.UUID, item_id: uuid.UUID, ctx: Ctx = Depends(kds_ctx)):
    t = ks.load_ticket(ctx.db, ticket_id, ctx.principal.location_id)
    ks.toggle_item(ctx.db, t, item_id)
    ctx.db.commit()
    return t


@router.post("/kds/tickets/{ticket_id}/bump", response_model=TicketOut)
def kds_bump(ticket_id: uuid.UUID, ctx: Ctx = Depends(kds_ctx)):
    return _ticket_action(ctx, ticket_id, "bumped", ks.bump, ctx.principal.device_id)


@router.post("/kds/tickets/{ticket_id}/recall", response_model=TicketOut)
def kds_recall(ticket_id: uuid.UUID, ctx: Ctx = Depends(kds_ctx)):
    return _ticket_action(ctx, ticket_id, "recalled", ks.recall)


@router.post("/kds/tickets/{ticket_id}/priority", response_model=TicketOut)
def kds_priority(ticket_id: uuid.UUID, body: PriorityIn, ctx: Ctx = Depends(kds_ctx)):
    t = ks.load_ticket(ctx.db, ticket_id, ctx.principal.location_id)
    ks.set_priority(ctx.db, t, body.priority)
    ctx.db.commit()
    return t


@router.put("/kds/keys", response_model=KitchenSettingsOut)
def kds_share_keys(body: BumpKeysIn, ctx: Ctx = Depends(kds_ctx)):
    """'Apply this layout to all kitchen screens', from a kitchen screen."""
    device = ctx.db.get(Device, ctx.principal.device_id)
    return _save_keys(ctx, ctx.principal.location_id, body.keys, device.name)


@router.post("/kds/tickets/{ticket_id}/reprint", status_code=204)
def kds_reprint(ticket_id: uuid.UUID, ctx: Ctx = Depends(kds_ctx)):
    _ticket_action(ctx, ticket_id, "reprinted", ks.reprint)


# ---------- expo: the whole order across stations ----------
def _expo_out(order: Order, tickets: list[KitchenTicket]) -> ExpoOrderOut:
    last = tickets[-1]
    return ExpoOrderOut(
        order_id=order.id, order_number=order.order_number, channel=order.channel, table_label=last.table_label,
        customer_name=order.customer_name, dine_option=order.dine_option, server_name=last.server_name,
        order_notes=order.notes,
        is_rush=order.is_rush, fulfillment_status=order.fulfillment_status,
        first_fired_at=min(t.fired_at for t in tickets), ready_at=order.ready_at, picked_up_at=order.picked_up_at,
        tickets=[TicketOut.model_validate(t) for t in tickets])


@router.get("/kds/expo", response_model=list[ExpoOrderOut])
def kds_expo(view: str = Query(default="active", pattern="^(active|done)$"), ctx: Ctx = Depends(expo_ctx)):
    """Expo screen: every order in the kitchen or waiting to go out, with all of its station tickets."""
    out = [_expo_out(o, ts) for o, ts in ks.expo_orders(ctx.db, ctx.principal.location_id, view)]
    ctx.db.commit()  # last_seen_at
    return out


# ---------- takeout screen: pickup and delivery orders only ----------
def _takeout_out(db: Session, order: Order, tickets: list[KitchenTicket],
                 deliveries: dict[uuid.UUID, Delivery]) -> TakeoutOrderOut:
    d = deliveries.get(order.id)
    return TakeoutOrderOut(
        **_expo_out(order, tickets).model_dump(), lane=ks.takeout_lane(order), fulfillment_type=order.fulfillment_type,
        scheduled_for=order.scheduled_for, promised_at=order.promised_at,
        balance_due_cents=max(0, order.total_cents - order.paid_cents) if order.status != OrderStatus.VOIDED else 0,
        delivery=TakeoutDeliveryOut(provider=d.provider, status=d.status, courier_name=d.courier_name,
                                    pickup_eta=d.pickup_eta) if d else None)


@router.get("/kds/takeout", response_model=TakeoutBoardOut)
def kds_takeout(view: str = Query(default="active", pattern="^(active|done)$"), ctx: Ctx = Depends(takeout_ctx)):
    """Takeout screen: pickup and delivery orders (counter takeout, online pickup, delivery) with all their station
    tickets, plus scheduled orders that have not gone to the kitchen yet."""
    loc = ctx.principal.location_id
    rows = ks.expo_orders(ctx.db, loc, view, takeout_only=True)
    upcoming = ks.upcoming_takeout(ctx.db, loc) if view == "active" else []
    ids = [o.id for o, _ in rows]
    deliveries = ({d.order_id: d for d in ctx.db.scalars(select(Delivery).where(Delivery.order_id.in_(ids)))}
                  if ids else {})
    out = TakeoutBoardOut(
        orders=[_takeout_out(ctx.db, o, ts, deliveries) for o, ts in rows],
        upcoming=[UpcomingOrderOut(order_id=o.id, order_number=o.order_number, lane=ks.takeout_lane(o),
                                   customer_name=o.customer_name, fire_at=o.fire_at, promised_at=o.promised_at,
                                   item_count=sum(i.quantity for i in o.items if i.voided_at is None))
                  for o in upcoming])
    ctx.db.commit()  # last_seen_at
    return out


def _expo_order(ctx: Ctx, order_id: uuid.UUID) -> Order:
    order = ctx.db.scalar(select(Order).where(Order.id == order_id).with_for_update()
                          .execution_options(populate_existing=True))
    if order is None or order.location_id != ctx.principal.location_id:
        raise NotFound("Order not found")
    if not ks.is_takeout(order) and ctx.db.get(Device, ctx.principal.device_id).role == DeviceRole.TAKEOUT:
        raise NotFound("Order not found")  # dine-in orders are not the takeout screen's to hand over
    if order.status == OrderStatus.VOIDED:
        raise Conflict("Order is voided", code="order_not_editable")
    return order


def _by(ctx: Ctx) -> str:
    return ctx.db.get(Device, ctx.principal.device_id).role.value


@router.post("/kds/orders/{order_id}/picked-up", status_code=204)
def kds_picked_up(order_id: uuid.UUID, ctx: Ctx = Depends(handoff_ctx)):
    """Expo or the takeout screen hands the order over (collected, given to the driver, or served to the table)."""
    order = _expo_order(ctx, order_id)
    ks.mark_picked_up(ctx.db, order)
    audit(ctx, "order.picked_up", entity_type="order", entity_id=order.id, data={"by": _by(ctx)})
    ctx.db.commit()


@router.post("/kds/orders/{order_id}/undo-pickup", status_code=204)
def kds_undo_pickup(order_id: uuid.UUID, ctx: Ctx = Depends(handoff_ctx)):
    order = _expo_order(ctx, order_id)
    ks.undo_pickup(ctx.db, order)
    audit(ctx, "order.pickup_undone", entity_type="order", entity_id=order.id, data={"by": _by(ctx)})
    ctx.db.commit()


@router.post("/kds/orders/{order_id}/rush", status_code=204)
def kds_rush(order_id: uuid.UUID, body: PriorityIn, ctx: Ctx = Depends(handoff_ctx)):
    order = _expo_order(ctx, order_id)
    ks.set_rush(ctx.db, order, body.priority)
    audit(ctx, "order.rush", entity_type="order", entity_id=order.id, data={"rush": body.priority, "by": _by(ctx)})
    ctx.db.commit()


# ---------- "Now ready" board ----------
def _first_name(name: str | None) -> str | None:
    return name.split()[0][:20] if name and name.strip() else None


@router.get("/board", response_model=BoardOut)
def board(ctx: Ctx = Depends(board_ctx)):
    """Customer-facing pickup board: order numbers being prepared and ready. Takeout-style orders only;
    names only if the location enables it (first name only)."""
    loc = ctx.db.get(Location, ctx.principal.location_id)
    s = ks.settings_for(ctx.db, loc.id)
    ts = utcnow()
    base = select(Order).where(Order.location_id == loc.id, Order.channel != OrderChannel.DINE_IN,
                               Order.status != OrderStatus.VOIDED, Order.opened_at >= ts - timedelta(hours=12))
    preparing = ctx.db.scalars(base.where(Order.fulfillment_status == FulfillmentStatus.IN_KITCHEN)
                               .order_by(Order.order_number)).all()
    ready = ctx.db.scalars(base.where(Order.fulfillment_status == FulfillmentStatus.READY,
                                      Order.ready_at >= ts - timedelta(minutes=s.board_clear_minutes))
                           .order_by(Order.ready_at.desc())).all()

    def entry(o: Order) -> BoardEntry:
        return BoardEntry(order_number=o.order_number, ready_at=o.ready_at,
                          name=_first_name(o.customer_name) if s.board_show_names else None)

    out = BoardOut(location_name=loc.name, preparing=[entry(o) for o in preparing], ready=[entry(o) for o in ready],
                   server_time=ts)
    ctx.db.commit()
    return out


# ---------- POS: kitchen status, rush, picked up ----------
POS = require_pos(P.POS_ACCESS, P.ORDERS_CREATE)


@router.get("/orders/{order_id}/tickets", response_model=list[TicketOut])
def order_tickets(order_id: uuid.UUID, ctx: Ctx = Depends(require(P.POS_ACCESS))):
    order = order_svc.load(ctx, order_id)
    return ctx.db.scalars(select(KitchenTicket).where(KitchenTicket.order_id == order.id)
                          .order_by(KitchenTicket.fired_at, KitchenTicket.station_name)).all()


@router.post("/orders/{order_id}/rush", status_code=204)
def order_rush(order_id: uuid.UUID, body: PriorityIn, ctx: Ctx = Depends(POS)):
    order = order_svc.load_editable(ctx, order_id)
    ks.set_rush(ctx.db, order, body.priority)
    audit(ctx, "order.rush", entity_type="order", entity_id=order.id, data={"rush": body.priority})
    ctx.db.commit()


@router.post("/orders/{order_id}/picked-up", status_code=204)
def order_picked_up(order_id: uuid.UUID, ctx: Ctx = Depends(POS)):
    """Hand-off: the customer collected a ready order (or a ready dine-in order was served)."""
    order = order_svc.load(ctx, order_id, for_update=True)
    if order.status == OrderStatus.VOIDED:
        raise Conflict("Order is voided", code="order_not_editable")
    ks.mark_picked_up(ctx.db, order)
    audit(ctx, "order.picked_up", entity_type="order", entity_id=order.id)
    ctx.db.commit()


@router.get("/pos/kitchen/ready", response_model=list[ReadyOrderOut])
def pos_ready(ctx: Ctx = Depends(require_pos(P.POS_ACCESS))):
    """Orders at this location whose food is ready and not yet handed over (for a POS banner)."""
    ts = utcnow()
    rows = ctx.db.scalars(select(Order).where(
        Order.location_id == ctx.principal.location_id, Order.fulfillment_status == FulfillmentStatus.READY,
        Order.status != OrderStatus.VOIDED, Order.ready_at >= ts - timedelta(hours=12)).order_by(Order.ready_at)).all()
    return [ReadyOrderOut(order_id=o.id, order_number=o.order_number, channel=o.channel, customer_name=o.customer_name,
                          table_id=o.table_id, ready_at=o.ready_at) for o in rows]


# ---------- admin: settings ----------
def _loc(ctx: Ctx, location_id: uuid.UUID) -> Location:
    ctx.principal.require_location(location_id)
    return get_or_404(ctx.db, Location, location_id, "Location")


@router.get("/locations/{location_id}/kitchen-settings", response_model=KitchenSettingsOut)
def get_kitchen_settings(location_id: uuid.UUID, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    _loc(ctx, location_id)
    s = ks.settings_for(ctx.db, location_id)
    ctx.db.commit()
    return _settings_out(s)


@router.put("/locations/{location_id}/kitchen-settings", response_model=KitchenSettingsOut)
def put_kitchen_settings(location_id: uuid.UUID, body: KitchenSettingsIn,
                         ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    _loc(ctx, location_id)
    s = ks.settings_for(ctx.db, location_id)
    changes = apply_patch(s, body.model_dump())
    if changes:
        audit(ctx, "kitchen.settings_updated", entity_type="location", entity_id=location_id, data=changes,
              location_id=location_id)
        notify(ctx.db, location_id, "kitchen")
        notify(ctx.db, location_id, "config")
    ctx.db.commit()
    return _settings_out(s)


def _save_keys(ctx: Ctx, location_id: uuid.UUID, keys: dict | None, by: str) -> KitchenSettingsOut:
    s = ks.settings_for(ctx.db, location_id)
    s.bump_keys = keys
    s.bump_keys_updated_at, s.bump_keys_updated_by = (utcnow(), by[:120]) if keys is not None else (None, None)
    audit(ctx, "kitchen.bump_keys_updated" if keys is not None else "kitchen.bump_keys_reset", entity_type="location",
          entity_id=location_id, location_id=location_id, data={"by": by})
    notify(ctx.db, location_id, "config")  # every kitchen screen here reloads its layout
    ctx.db.commit()
    return _settings_out(s)


@router.put("/locations/{location_id}/kitchen-keys", response_model=KitchenSettingsOut)
def put_kitchen_keys(location_id: uuid.UUID, body: BumpKeysIn, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    """Bump bar layout for every kitchen screen at this location (a screen can still keep its own)."""
    _loc(ctx, location_id)
    return _save_keys(ctx, location_id, body.keys, "Back office")


@router.delete("/locations/{location_id}/kitchen-keys", response_model=KitchenSettingsOut)
def delete_kitchen_keys(location_id: uuid.UUID, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    """Back to the built-in default layout."""
    _loc(ctx, location_id)
    return _save_keys(ctx, location_id, None, "Back office")


# ---------- admin: stations ----------
def _check_printer(ctx: Ctx, printer_id: uuid.UUID | None, location_id: uuid.UUID) -> None:
    if printer_id is None:
        return
    p = ctx.db.get(KitchenPrinter, printer_id)
    if p is None or p.location_id != location_id:
        raise AppError("Printer not found at this location", code="invalid_printer")


@router.get("/kitchen-stations", response_model=list[StationOut])
def list_stations(location_id: uuid.UUID, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    _loc(ctx, location_id)
    out = ks.stations(ctx.db, location_id)
    ctx.db.commit()
    return out


@router.post("/kitchen-stations", response_model=StationOut, status_code=201)
def create_station(body: StationIn, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    _loc(ctx, body.location_id)
    ks.default_station(ctx.db, body.location_id)
    _check_printer(ctx, body.printer_id, body.location_id)
    _check_printer(ctx, body.label_printer_id, body.location_id)
    if ctx.db.scalar(select(KitchenStation).where(KitchenStation.location_id == body.location_id,
                                                  func.lower(KitchenStation.name) == body.name.lower())):
        raise Conflict("A station with that name already exists", code="duplicate_name")
    st = KitchenStation(**body.model_dump(), is_default=False, is_active=True)
    ctx.db.add(st)
    ctx.db.flush()
    audit(ctx, "kitchen.station_created", entity_type="kitchen_station", entity_id=st.id,
          location_id=st.location_id, data={"name": st.name, "kind": st.kind.value})
    notify(ctx.db, st.location_id, "kitchen")
    ctx.db.commit()
    return st


@router.patch("/kitchen-stations/{station_id}", response_model=StationOut)
def patch_station(station_id: uuid.UUID, body: StationPatch, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    st = get_or_404(ctx.db, KitchenStation, station_id, "Station")
    ctx.principal.require_location(st.location_id)
    data = body.model_dump(exclude_unset=True)
    for k in ("printer_id", "label_printer_id"):
        if k in data:
            _check_printer(ctx, data[k], st.location_id)
    if st.is_default and data.get("is_active") is False:
        raise Conflict("The default station cannot be turned off", code="default_station")
    if data.get("name") and data["name"].lower() != st.name.lower() and ctx.db.scalar(select(KitchenStation).where(
            KitchenStation.location_id == st.location_id, func.lower(KitchenStation.name) == data["name"].lower())):
        raise Conflict("A station with that name already exists", code="duplicate_name")
    changes = apply_patch(st, data)
    if changes:
        audit(ctx, "kitchen.station_updated", entity_type="kitchen_station", entity_id=st.id,
              location_id=st.location_id, data=changes)
        notify(ctx.db, st.location_id, "kitchen")
    ctx.db.commit()
    return st


@router.delete("/kitchen-stations/{station_id}", status_code=204)
def delete_station(station_id: uuid.UUID, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    """Delete a station. Its routing rules go with it (those items fall back to the default station);
    open tickets move to the default station."""
    st = get_or_404(ctx.db, KitchenStation, station_id, "Station")
    ctx.principal.require_location(st.location_id)
    if st.is_default:
        raise Conflict("The default station cannot be deleted", code="default_station")
    default = ks.default_station(ctx.db, st.location_id)
    for t in ctx.db.scalars(select(KitchenTicket).where(KitchenTicket.station_id == st.id,
                                                        KitchenTicket.status.in_(ks.ACTIVE))):
        t.station_id, t.station_name = default.id, default.name
    audit(ctx, "kitchen.station_deleted", entity_type="kitchen_station", entity_id=st.id,
          location_id=st.location_id, data={"name": st.name})
    notify(ctx.db, st.location_id, "kitchen")
    ctx.db.delete(st)
    ctx.db.commit()


# ---------- admin: routing ----------
@router.get("/locations/{location_id}/kitchen-routes", response_model=list[RouteOut])
def get_routes(location_id: uuid.UUID, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    _loc(ctx, location_id)
    return ctx.db.scalars(select(KitchenRoute).where(KitchenRoute.location_id == location_id)).all()


@router.put("/locations/{location_id}/kitchen-routes", response_model=list[RouteOut])
def put_routes(location_id: uuid.UUID, body: RoutesIn, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    """Replace the location's routing rules. Products/categories without a rule use the default station."""
    _loc(ctx, location_id)
    station_ids = {s.id for s in ks.stations(ctx.db, location_id)}
    product_ids = {r.product_id for r in body.routes if r.product_id}
    category_ids = {r.category_id for r in body.routes if r.category_id}
    if len(product_ids) + len(category_ids) != len(body.routes):
        raise AppError("Each product or category may appear once", code="duplicate_route")
    if any(r.station_id and r.station_id not in station_ids for r in body.routes):
        raise AppError("Station not found at this location", code="invalid_station")
    if product_ids and len(ctx.db.scalars(select(Product.id).where(Product.id.in_(product_ids))).all()) != len(
            product_ids):
        raise AppError("Product not found", code="invalid_product")
    if category_ids and len(ctx.db.scalars(select(MenuCategory.id).where(MenuCategory.id.in_(category_ids))).all()) \
            != len(category_ids):
        raise AppError("Category not found", code="invalid_category")
    for r in ctx.db.scalars(select(KitchenRoute).where(KitchenRoute.location_id == location_id)):
        ctx.db.delete(r)
    ctx.db.flush()
    rows = [KitchenRoute(location_id=location_id, **r.model_dump()) for r in body.routes]
    ctx.db.add_all(rows)
    audit(ctx, "kitchen.routes_updated", entity_type="location", entity_id=location_id, location_id=location_id,
          data={"rules": len(rows)})
    ctx.db.commit()
    return rows


# ---------- admin: printers ----------
ONLINE_WINDOW = timedelta(minutes=2)


def _printer_out(db: Session, p: KitchenPrinter) -> PrinterOut:
    out = PrinterOut.model_validate(p)
    out.online = bool(p.last_poll_at and utcnow() - p.last_poll_at < ONLINE_WINDOW)
    out.queued_jobs = db.scalar(select(func.count()).select_from(PrintJob).where(
        PrintJob.printer_id == p.id, PrintJob.status.in_((PrintJobStatus.QUEUED, PrintJobStatus.PRINTING)))) or 0
    return out


def _setup(db: Session, p: KitchenPrinter, secret: str | None) -> PrinterSetupOut:
    if p.protocol == PrinterProtocol.TERMINAL:
        return PrinterSetupOut(printer=_printer_out(db, p))
    s = get_settings()
    path = "/print/star" if p.protocol.value == "star_cloudprnt" else "/print/epson"
    return PrinterSetupOut(printer=_printer_out(db, p), server_url=f"{s.public_api_base}{path}",
                           username=str(p.id), password=secret, poll_interval_seconds=POLL_SECONDS)


@router.get("/kitchen-printers", response_model=list[PrinterOut])
def list_printers(location_id: uuid.UUID, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    _loc(ctx, location_id)
    rows = ctx.db.scalars(select(KitchenPrinter).where(KitchenPrinter.location_id == location_id)
                          .order_by(KitchenPrinter.name)).all()
    return [_printer_out(ctx.db, p) for p in rows]


def _check_relay(ctx: Ctx, device_id: uuid.UUID, location_id: uuid.UUID) -> None:
    d = ctx.db.get(Device, device_id)
    if (d is None or d.location_id != location_id
            or d.role not in (DeviceRole.POS, DeviceRole.KDS, DeviceRole.EXPO, DeviceRole.TAKEOUT)
            or d.status != DeviceStatus.ACTIVE):
        raise AppError("Choose an active POS terminal or kitchen display at this location", code="invalid_device")


@router.post("/kitchen-printers", response_model=PrinterSetupOut, status_code=201)
def create_printer(body: PrinterIn, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    """Add a printer. Cloud printers get a password, shown only once (rotate it if it is lost).
    Terminal printers are then connected on the chosen terminal (USB or Bluetooth)."""
    _loc(ctx, body.location_id)
    if body.relay_device_id:
        _check_relay(ctx, body.relay_device_id, body.location_id)
    terminal = body.protocol == PrinterProtocol.TERMINAL
    secret = None if terminal else secrets.token_urlsafe(24)
    p = KitchenPrinter(**body.model_dump(), secret_hash=sha256_hex(secret or secrets.token_hex(32)), is_active=True)
    ctx.db.add(p)
    ctx.db.flush()
    audit(ctx, "kitchen.printer_created", entity_type="kitchen_printer", entity_id=p.id, location_id=p.location_id,
          data={"name": p.name, "protocol": p.protocol.value})
    out = _setup(ctx.db, p, secret)
    ks.printer_job_queued(ctx.db, p)  # terminal printers: the terminal picks up the new printer
    ctx.db.commit()
    return out


def _printer(ctx: Ctx, printer_id: uuid.UUID) -> KitchenPrinter:
    p = get_or_404(ctx.db, KitchenPrinter, printer_id, "Printer")
    ctx.principal.require_location(p.location_id)
    return p


@router.patch("/kitchen-printers/{printer_id}", response_model=PrinterOut)
def patch_printer(printer_id: uuid.UUID, body: PrinterPatch, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    p = _printer(ctx, printer_id)
    data = body.model_dump(exclude_unset=True)
    if data.get("paper_width_mm") not in (None, 58, 80):
        raise AppError("paper_width_mm must be 58 or 80", code="validation_error")
    if p.protocol != PrinterProtocol.TERMINAL and data.get("relay_device_id"):
        raise AppError("Only printers attached to a terminal have a terminal", code="validation_error")
    if "relay_device_id" in data:
        if data["relay_device_id"] is None:
            raise AppError("Choose the terminal this printer is attached to", code="validation_error")
        _check_relay(ctx, data["relay_device_id"], p.location_id)
    changes = apply_patch(p, data)
    if changes:
        audit(ctx, "kitchen.printer_updated", entity_type="kitchen_printer", entity_id=p.id,
              location_id=p.location_id, data=changes)
        ks.printer_job_queued(ctx.db, p)
    ctx.db.commit()
    return _printer_out(ctx.db, p)


@router.post("/kitchen-printers/{printer_id}/rotate-secret", response_model=PrinterSetupOut)
def rotate_printer_secret(printer_id: uuid.UUID, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    p = _printer(ctx, printer_id)
    if p.protocol == PrinterProtocol.TERMINAL:
        raise Conflict("Printers attached to a terminal have no password", code="no_secret")
    secret = secrets.token_urlsafe(24)
    p.secret_hash = sha256_hex(secret)
    audit(ctx, "kitchen.printer_secret_rotated", entity_type="kitchen_printer", entity_id=p.id,
          location_id=p.location_id)
    out = _setup(ctx.db, p, secret)
    ctx.db.commit()
    return out


@router.delete("/kitchen-printers/{printer_id}", status_code=204)
def delete_printer(printer_id: uuid.UUID, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    p = _printer(ctx, printer_id)
    audit(ctx, "kitchen.printer_deleted", entity_type="kitchen_printer", entity_id=p.id, location_id=p.location_id,
          data={"name": p.name})
    ks.printer_job_queued(ctx.db, p)
    ctx.db.delete(p)
    ctx.db.commit()


@router.post("/kitchen-printers/{printer_id}/test", response_model=PrintJobOut, status_code=201)
def test_printer(printer_id: uuid.UUID, ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    p = _printer(ctx, printer_id)
    if not p.is_active:
        raise Conflict("Printer is turned off", code="printer_disabled")
    loc = ctx.db.get(Location, p.location_id)
    job = PrintJob(printer_id=p.id, kind=PrintJobKind.TEST, document=printing.test_document(p.name, loc.name))
    ctx.db.add(job)
    ks.printer_job_queued(ctx.db, p)
    ctx.db.commit()
    return job


@router.get("/kitchen-printers/{printer_id}/jobs", response_model=list[PrintJobOut])
def printer_jobs(printer_id: uuid.UUID, limit: int = Query(default=20, ge=1, le=100),
                 ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    p = _printer(ctx, printer_id)
    return ctx.db.scalars(select(PrintJob).where(PrintJob.printer_id == p.id)
                          .order_by(PrintJob.created_at.desc()).limit(limit)).all()


# ---------- printers attached to a terminal (USB / Bluetooth), relayed by that terminal ----------
def relay_ctx(request: Request, db: Session = Depends(get_db), pos_device: str | None = Cookie(default=None)) -> Ctx:
    return _device_ctx(request, db, pos_device, (DeviceRole.POS, DeviceRole.KDS, DeviceRole.EXPO, DeviceRole.TAKEOUT))


def _relayed(ctx: Ctx, printer_id: uuid.UUID) -> KitchenPrinter:
    p = ctx.db.get(KitchenPrinter, printer_id)
    if p is None or p.protocol != PrinterProtocol.TERMINAL or p.relay_device_id != ctx.principal.device_id:
        raise NotFound("Printer not found")
    return p


@router.get("/device-print/printers", response_model=list[RelayPrinterOut])
def relay_printers(ctx: Ctx = Depends(relay_ctx)):
    """Printers this terminal is responsible for."""
    rows = ctx.db.scalars(select(KitchenPrinter).where(KitchenPrinter.protocol == PrinterProtocol.TERMINAL,
                                                       KitchenPrinter.relay_device_id == ctx.principal.device_id)
                          .order_by(KitchenPrinter.name)).all()
    out = [RelayPrinterOut(**RelayPrinterOut.model_validate(p).model_dump(exclude={"queued_jobs"}),
                           queued_jobs=_printer_out(ctx.db, p).queued_jobs) for p in rows]
    ctx.db.commit()
    return out


@router.post("/device-print/printers/{printer_id}/status", status_code=204)
def relay_status(printer_id: uuid.UUID, body: RelayStatusIn, ctx: Ctx = Depends(relay_ctx)):
    """Heartbeat from the terminal: whether it has a live connection to the printer."""
    p = _relayed(ctx, printer_id)
    if body.connected:
        p.last_poll_at = utcnow()
        p.last_status = f"Connected ({body.connection})" if body.connection else "Connected"
    else:
        p.last_status = (body.message or "Not connected on the terminal")[:200]
    ctx.db.commit()


@router.post("/device-print/printers/{printer_id}/next", response_model=RelayJobOut,
             responses={204: {"description": "No job waiting"}})
def relay_next(printer_id: uuid.UUID, ctx: Ctx = Depends(relay_ctx)):
    """Claim the next job, rendered in the printer's command language. 204 when there is none."""
    p = _relayed(ctx, printer_id)
    if not p.is_active:
        raise Conflict("Printer is turned off", code="printer_disabled")
    p.last_poll_at = utcnow()
    job = next_job(ctx.db, p, claim=True)
    if job is None:
        ctx.db.commit()
        return Response(status_code=204)
    render = printing.to_starprnt if p.command_set == PrinterCommandSet.STARPRNT else printing.to_escpos
    out = RelayJobOut(job_id=job.id, kind=job.kind,
                      data_base64=base64.b64encode(render(job.document, p.paper_width_mm)).decode())
    ctx.db.commit()
    return out


@router.post("/device-print/jobs/{job_id}/result", status_code=204)
def relay_result(job_id: uuid.UUID, body: RelayResultIn, ctx: Ctx = Depends(relay_ctx)):
    """The terminal reports whether the bytes reached the printer. Failures are retried (3 tries)."""
    job = ctx.db.get(PrintJob, job_id)
    if job is None:
        raise NotFound("Print job not found")
    _relayed(ctx, job.printer_id)
    if job.status == PrintJobStatus.PRINTING:
        finish(job, body.ok, "Sent to printer" if body.ok else (body.message or "Could not reach the printer"))
    ctx.db.commit()


# ---------- reporting ----------
@router.get("/kitchen/performance", response_model=PerformanceOut)
def performance(location_id: uuid.UUID, since: datetime | None = None, until: datetime | None = None,
                ctx: Ctx = Depends(require(P.KITCHEN_MANAGE))):
    """Ticket times (fired to bumped) for completed tickets in the period: overall, by station, by
    hour of day (location time) and for the most-ordered items. Default period: today, location time."""
    loc = _loc(ctx, location_id)
    tz = ZoneInfo(loc.timezone)
    if since is None:
        since = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    until = until or utcnow() + timedelta(minutes=1)
    if until <= since or until - since > timedelta(days=93):
        raise AppError("Choose a period of up to 93 days", code="invalid_period")
    s = ks.settings_for(ctx.db, location_id)
    late = s.late_after_minutes * 60
    params = {"loc": location_id, "since": since, "until": until, "late": late, "tz": loc.timezone}
    total = _perf_simple(ctx.db, "'all'", "'All stations'", "", params)
    stations = _perf_simple(ctx.db, "COALESCE(t.station_id::text, 'none')", "MIN(t.station_name)",
                            "GROUP BY 1", params, "ORDER BY tickets DESC")
    hours = _perf_simple(ctx.db, "EXTRACT(HOUR FROM t.fired_at AT TIME ZONE :tz)::int",
                         "LPAD(EXTRACT(HOUR FROM t.fired_at AT TIME ZONE :tz)::int::text, 2, '0') || '\\:00'",
                         "GROUP BY 1, 2", params, "ORDER BY 1")
    products = _perf_products(ctx.db, params)
    open_q = select(KitchenTicket).where(KitchenTicket.location_id == location_id,
                                         KitchenTicket.status.in_(ks.ACTIVE))
    open_now = ctx.db.scalars(open_q).all()
    cutoff = utcnow() - timedelta(seconds=late)
    ctx.db.commit()
    empty = PerfRow(key="all", label="All stations", tickets=0, items=0, avg_seconds=None, p90_seconds=None, late=0)
    return PerformanceOut(location_id=location_id, since=since, until=until, late_after_minutes=s.late_after_minutes,
                          total=total[0] if total else empty, stations=stations, hours=hours, products=products,
                          open_tickets=len(open_now), open_late=sum(1 for t in open_now if t.fired_at < cutoff))


_TICKETS = """
WITH t AS (
  SELECT kt.id, kt.station_id, kt.station_name, kt.fired_at, EXTRACT(EPOCH FROM (kt.done_at - kt.fired_at)) AS secs,
         (SELECT COALESCE(SUM(quantity), 0) FROM kitchen_ticket_items i WHERE i.ticket_id = kt.id
            AND i.status <> 'voided') AS qty
  FROM kitchen_tickets kt
  WHERE kt.location_id = :loc AND kt.status = 'done' AND kt.fired_at >= :since AND kt.fired_at < :until
)
"""


def _rows(db: Session, sql: str, params: dict) -> list[PerfRow]:
    return [PerfRow(key=str(r.key), label=str(r.label), tickets=r.tickets, items=int(r.items),
                    avg_seconds=float(r.avg_seconds) if r.avg_seconds is not None else None,
                    p90_seconds=float(r.p90_seconds) if r.p90_seconds is not None else None, late=r.late)
            for r in db.execute(text(sql), params)]


def _perf_simple(db: Session, key: str, label: str, group: str, params: dict, order: str = "") -> list[PerfRow]:
    sql = _TICKETS + f"""
SELECT {key} AS key, {label} AS label, COUNT(*) AS tickets, COALESCE(SUM(t.qty), 0) AS items,
       AVG(t.secs) AS avg_seconds, PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY t.secs) AS p90_seconds,
       COUNT(*) FILTER (WHERE t.secs > :late) AS late
FROM t {group} HAVING COUNT(*) > 0 {order}"""
    return _rows(db, sql, params)


def _perf_products(db: Session, params: dict) -> list[PerfRow]:
    sql = _TICKETS + """
SELECT i.name AS key, i.name AS label, COUNT(DISTINCT t.id) AS tickets, SUM(i.quantity) AS items,
       AVG(t.secs) AS avg_seconds, PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY t.secs) AS p90_seconds,
       COUNT(DISTINCT t.id) FILTER (WHERE t.secs > :late) AS late
FROM t JOIN kitchen_ticket_items i ON i.ticket_id = t.id AND i.status <> 'voided'
GROUP BY i.name ORDER BY items DESC, i.name LIMIT 15"""
    return _rows(db, sql, params)
