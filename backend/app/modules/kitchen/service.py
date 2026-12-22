"""Kitchen engine: routes fired items to stations, keeps tickets and the order's fulfillment status
in step, and queues chits for cloud printers. The orders module calls ``fire``, ``item_voided`` and
``order_voided``; screens call the ticket actions."""
import uuid
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.deps import utcnow
from app.core.errors import Conflict, NotFound
from app.models import (
    CategoryProduct, DiningTable, Employee, KitchenPrinter, KitchenRoute, KitchenSettings, KitchenStation,
    KitchenTicket, KitchenTicketItem, Location, Order, OrderItem, PrintJob,
)
from app.models.enums import (
    FulfillmentStatus, FulfillmentType, OnlineState, OrderChannel, OrderStatus, PrinterProtocol, PrintJobKind,
    StationKind, TicketItemStatus, TicketStatus,
)
from app.modules.kitchen import printing
from app.modules.kitchen.realtime import notify

ACTIVE = (TicketStatus.NEW, TicketStatus.PREPARING)
DEFAULT_STATION_NAME = "Kitchen"


# ---------- settings & stations ----------
def settings_for(db: Session, location_id: uuid.UUID) -> KitchenSettings:
    s = db.get(KitchenSettings, location_id)
    if s is None:
        db.execute(insert(KitchenSettings).values(location_id=location_id, tenant_id=db.info["tenant_id"])
                   .on_conflict_do_nothing(index_elements=["location_id"]))
        s = db.get(KitchenSettings, location_id, populate_existing=True)
    return s


def default_station(db: Session, location_id: uuid.UUID) -> KitchenStation:
    q = select(KitchenStation).where(KitchenStation.location_id == location_id, KitchenStation.is_default.is_(True))
    st = db.scalar(q)
    if st is None:
        db.execute(insert(KitchenStation).values(
            id=uuid.uuid4(), tenant_id=db.info["tenant_id"], location_id=location_id, name=DEFAULT_STATION_NAME,
            kind=StationKind.GENERAL.value, is_default=True, is_active=True, sort_order=0,
        ).on_conflict_do_nothing())
        st = db.scalar(q)
    return st


def stations(db: Session, location_id: uuid.UUID, *, active_only: bool = False) -> list[KitchenStation]:
    default_station(db, location_id)
    q = select(KitchenStation).where(KitchenStation.location_id == location_id)
    if active_only:
        q = q.where(KitchenStation.is_active.is_(True))
    return list(db.scalars(q.order_by(KitchenStation.sort_order, KitchenStation.name)))


_SKIP = object()  # routed to "no kitchen"


def resolver(db: Session, location_id: uuid.UUID):  # noqa: ANN201
    """Return f(product_id) -> station | _SKIP. Product rule, then category rule, then default."""
    by_id = {s.id: s for s in stations(db, location_id)}
    default = next(s for s in by_id.values() if s.is_default)
    product_rules, category_rules = {}, {}
    for r in db.scalars(select(KitchenRoute).where(KitchenRoute.location_id == location_id)):
        (product_rules if r.product_id else category_rules)[r.product_id or r.category_id] = r.station_id
    cats_by_product: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    if category_rules:
        for link in db.scalars(select(CategoryProduct).where(CategoryProduct.category_id.in_(category_rules.keys()))):
            cats_by_product[link.product_id].append(link.category_id)

    def station_of(station_id):  # noqa: ANN001, ANN202
        if station_id is None:
            return _SKIP
        st = by_id.get(station_id)
        return st if st is not None and st.is_active else default

    def resolve(product_id: uuid.UUID | None):  # noqa: ANN202
        if product_id in product_rules:
            return station_of(product_rules[product_id])
        for cat in sorted(cats_by_product.get(product_id, []), key=str):
            return station_of(category_rules[cat])
        return default

    return resolve


# ---------- firing ----------
def _employee_name(db: Session, employee_id: uuid.UUID | None) -> str | None:
    e = db.get(Employee, employee_id) if employee_id else None
    return (e.display_name or e.first_name) if e else None


def fire(db: Session, order: Order, items: list[OrderItem], *, rush: bool = False,
         deduct: bool = True) -> list[KitchenTicket]:
    """Create one ticket per station for the items just sent, and queue their chits. Their recipe quantities
    come out of the location's stock here (every channel sends through this function). A remake passes
    ``deduct=False``: its stock is recorded as waste by the caller."""
    from app.modules.inventory import service as inventory

    if deduct:
        inventory.deduct_for_fire(db, order, items)
    if rush:
        order.is_rush = True
    resolve = resolver(db, order.location_id)
    # (item, component): a catering package line goes to the kitchen as its components, each to its own station
    groups: dict[uuid.UUID, tuple[KitchenStation, list[tuple[OrderItem, dict | None]]]] = {}
    for it in items:
        for comp in (it.components or [None]):
            pid = it.product_id if comp is None else (uuid.UUID(comp["product_id"]) if comp.get("product_id") else None)
            st = resolve(pid)
            if st is _SKIP:
                continue
            groups.setdefault(st.id, (st, []))[1].append((it, comp))
    if not groups:
        _sync_order(db, order)
        return []
    db.flush()
    previous = db.scalar(select(KitchenTicket.fire_number).where(KitchenTicket.order_id == order.id)
                         .order_by(KitchenTicket.fire_number.desc()).limit(1)) or 0
    table = db.get(DiningTable, order.table_id) if order.table_id else None
    server = _employee_name(db, order.server_employee_id)
    tickets = []
    for st, its in sorted(groups.values(), key=lambda g: (g[0].sort_order, g[0].name)):
        t = KitchenTicket(
            location_id=order.location_id, order_id=order.id, station_id=st.id, station_name=st.name,
            order_number=order.order_number, fire_number=previous + 1, channel=order.channel,
            table_label=table.label if table else None, customer_name=order.customer_name, server_name=server,
            dine_option=order.dine_option,
            order_notes=order.notes, status=TicketStatus.NEW, priority=order.is_rush, fired_at=utcnow(),
        )
        t.items = [KitchenTicketItem(
            order_item_id=it.id, product_id=it.product_id, position=n, name=it.name, variant_name=it.variant_name,
            quantity=it.quantity, modifiers=[m.name for m in it.modifiers], notes=it.notes, seat=it.seat,
            course=it.course,
        ) if comp is None else KitchenTicketItem(
            order_item_id=it.id, product_id=uuid.UUID(comp["product_id"]) if comp.get("product_id") else None,
            position=n, name=comp["name"], variant_name=None, quantity=max(int(comp["quantity"]), 1),
            modifiers=([*comp["modifiers"], f"({comp['deal']})"] if "deal" in comp  # a meal deal
                       else [f"for {it.name} × {it.quantity}"]),
            notes=it.notes, seat=it.seat if "deal" in comp else None, course=it.course if "deal" in comp else None,
        ) for n, (it, comp) in enumerate(its)]
        db.add(t)
        tickets.append(t)
        _queue_print(db, st, t, PrintJobKind.TICKET)
        _queue_labels(db, st, t)
    db.flush()
    _sync_order(db, order)
    notify(db, order.location_id, "kitchen")
    return tickets


def _queue_print(db: Session, station: KitchenStation | None, t: KitchenTicket, kind: PrintJobKind,
                 items=None) -> PrintJob | None:  # noqa: ANN001
    if station is None or station.printer_id is None:
        return None
    printer = db.get(KitchenPrinter, station.printer_id)
    if printer is None or not printer.is_active:
        return None
    tz = db.get(Location, t.location_id).timezone
    job = PrintJob(printer_id=printer.id, ticket_id=t.id, kind=kind,
                   document=printing.ticket_document(t, kind, tz, items))
    db.add(job)
    printer_job_queued(db, printer)
    return job


def _queue_labels(db: Session, station: KitchenStation, t: KitchenTicket) -> None:
    """Cup labels for a station with a label printer: one job (one sticker) per cup."""
    if station.label_printer_id is None:
        return
    printer = db.get(KitchenPrinter, station.label_printer_id)
    if printer is None or not printer.is_active:
        return
    for doc in printing.label_documents(t, db.get(Location, t.location_id).timezone):
        db.add(PrintJob(printer_id=printer.id, ticket_id=t.id, kind=PrintJobKind.LABEL, document=doc))
    printer_job_queued(db, printer)


def printer_job_queued(db: Session, printer: KitchenPrinter) -> None:
    """Wake the terminal that relays this printer, for a new job or a set-up change (cloud printers poll
    by themselves)."""
    if printer.protocol == PrinterProtocol.TERMINAL:
        notify(db, printer.location_id, "print")


# ---------- order hooks ----------
def _ticket_items_for(db: Session, order_item_ids: list[uuid.UUID]) -> list[KitchenTicketItem]:
    if not order_item_ids:
        return []
    return list(db.scalars(select(KitchenTicketItem).where(KitchenTicketItem.order_item_id.in_(order_item_ids))))


def item_voided(db: Session, order: Order, item: OrderItem) -> None:
    """A sent item was voided: strike it on the screen and print a void slip. Its ingredients go back to stock
    if the kitchen had not started it, otherwise they are recorded as waste."""
    from app.modules.inventory import service as inventory

    inventory.reverse_item(db, order, item, made=inventory.was_made(db, item.id),
                           employee_id=item.voided_by_employee_id)
    ts = utcnow()
    touched = False
    for ti in _ticket_items_for(db, [item.id]):
        if ti.status == TicketItemStatus.VOIDED:
            continue
        ti.status, ti.voided_at = TicketItemStatus.VOIDED, ts
        t = ti.ticket
        if t.status != TicketStatus.VOIDED:
            if all(x.status == TicketItemStatus.VOIDED for x in t.items):
                t.status, t.voided_at = TicketStatus.VOIDED, ts
            _queue_print(db, db.get(KitchenStation, t.station_id) if t.station_id else None, t,
                         PrintJobKind.VOID, [ti])
        touched = True
    if touched:
        db.flush()
        _sync_order(db, order)
        notify(db, order.location_id, "kitchen")


def order_voided(db: Session, order: Order) -> None:
    from app.modules.inventory import service as inventory

    inventory.reverse_order(db, order)
    ts = utcnow()
    tickets = db.scalars(select(KitchenTicket).where(KitchenTicket.order_id == order.id,
                                                     KitchenTicket.status != TicketStatus.VOIDED)).all()
    for t in tickets:
        live = [i for i in t.items if i.status != TicketItemStatus.VOIDED]
        was_open = t.status in ACTIVE
        for i in live:
            i.status, i.voided_at = TicketItemStatus.VOIDED, ts
        t.status, t.voided_at = TicketStatus.VOIDED, ts
        if was_open and live:
            _queue_print(db, db.get(KitchenStation, t.station_id) if t.station_id else None, t,
                         PrintJobKind.VOID, live)
    order.fulfillment_status, order.ready_at = FulfillmentStatus.NONE, None
    if tickets:
        notify(db, order.location_id, "kitchen")
        notify(db, order.location_id, "orders")


def _sync_order(db: Session, order: Order) -> None:
    """Derive the order's fulfillment status from its tickets."""
    tickets = db.scalars(select(KitchenTicket).where(KitchenTicket.order_id == order.id,
                                                     KitchenTicket.status != TicketStatus.VOIDED)).all()
    before = order.fulfillment_status
    if not tickets:
        status, ready_at = (FulfillmentStatus.NONE, None)
        if order.picked_up_at:
            status = FulfillmentStatus.PICKED_UP
    elif any(t.status in ACTIVE for t in tickets):
        status, ready_at = FulfillmentStatus.IN_KITCHEN, None
        order.picked_up_at = None
    elif order.picked_up_at:
        status, ready_at = FulfillmentStatus.PICKED_UP, order.ready_at
    else:
        status, ready_at = FulfillmentStatus.READY, order.ready_at or max(t.done_at for t in tickets)
    order.fulfillment_status, order.ready_at = status, ready_at
    if status != before:
        notify(db, order.location_id, "orders")
        if order.online_state is not None:
            from app.modules.online.lifecycle import kitchen_changed  # customer messages ("ready for pickup")

            kitchen_changed(db, order, before)


def mark_picked_up(db: Session, order: Order) -> None:
    if order.fulfillment_status != FulfillmentStatus.READY:
        raise Conflict("Order is not ready yet", code="not_ready")
    order.picked_up_at = utcnow()
    order.fulfillment_status = FulfillmentStatus.PICKED_UP
    notify(db, order.location_id, "orders")
    if order.online_state is not None:
        from app.modules.online.lifecycle import handed_over

        handed_over(db, order)


def undo_pickup(db: Session, order: Order) -> None:
    """A hand-off tapped by mistake: the order is ready again."""
    if order.fulfillment_status != FulfillmentStatus.PICKED_UP or order.picked_up_at is None:
        raise Conflict("Order was not handed over", code="not_picked_up")
    order.picked_up_at = None
    db.flush()
    _sync_order(db, order)


# Orders that leave the building: everything but dine-in (POS tables and QR-code orders at a table).
TAKEOUT_FILTER = (Order.channel.notin_((OrderChannel.DINE_IN, OrderChannel.QR)),
                  or_(Order.fulfillment_type.is_(None), Order.fulfillment_type != FulfillmentType.TABLE))


def is_takeout(order: Order) -> bool:
    return (order.channel not in (OrderChannel.DINE_IN, OrderChannel.QR)
            and order.fulfillment_type != FulfillmentType.TABLE)


def takeout_lane(order: Order) -> str:
    """Which lane of the takeout screen an order belongs to."""
    if order.channel == OrderChannel.CATERING:
        return "catering"
    if order.fulfillment_type == FulfillmentType.DELIVERY or order.channel == OrderChannel.DELIVERY:
        return "delivery"
    return "online" if order.channel == OrderChannel.ONLINE else "counter"


def expo_orders(db: Session, location_id: uuid.UUID, view: str, *,
                takeout_only: bool = False) -> list[tuple[Order, list[KitchenTicket]]]:
    """Orders for the expo screen with all their tickets. ``active``: in the kitchen or ready and not yet
    handed over (rush first, then oldest). ``done``: handed over in the last 12 hours, newest first.
    ``takeout_only``: the takeout screen's orders (rush first, then the soonest due)."""
    since = utcnow() - timedelta(hours=12)
    q = select(Order).where(Order.location_id == location_id, Order.opened_at >= since)
    if takeout_only:
        q = q.where(*TAKEOUT_FILTER)
    if view == "active":
        q = q.where(Order.fulfillment_status.in_((FulfillmentStatus.IN_KITCHEN, FulfillmentStatus.READY)))
    else:
        q = (q.where(Order.fulfillment_status == FulfillmentStatus.PICKED_UP, Order.picked_up_at >= since)
             .order_by(Order.picked_up_at.desc()).limit(30))
    orders = list(db.scalars(q))
    if not orders:
        return []
    by_order: dict[uuid.UUID, list[KitchenTicket]] = defaultdict(list)
    for t in db.scalars(select(KitchenTicket).where(KitchenTicket.order_id.in_([o.id for o in orders]),
                                                    KitchenTicket.status != TicketStatus.VOIDED)
                        .order_by(KitchenTicket.fire_number, KitchenTicket.station_name)):
        by_order[t.order_id].append(t)
    rows = [(o, by_order[o.id]) for o in orders if by_order[o.id]]
    if view == "active":
        def due(r: tuple[Order, list[KitchenTicket]]) -> datetime:
            fired = min(t.fired_at for t in r[1])
            return r[0].promised_at if takeout_only and r[0].promised_at else fired

        rows.sort(key=lambda r: (not r[0].is_rush, due(r)))
    return rows


def upcoming_takeout(db: Session, location_id: uuid.UUID) -> list[Order]:
    """Accepted scheduled orders not yet in the kitchen (the next 12 hours), soonest first."""
    return list(db.scalars(select(Order).where(
        Order.location_id == location_id, *TAKEOUT_FILTER, Order.status == OrderStatus.OPEN,
        Order.online_state == OnlineState.ACCEPTED, Order.fulfillment_status == FulfillmentStatus.NONE,
        Order.fire_at.is_not(None), Order.fire_at <= utcnow() + timedelta(hours=12),
    ).order_by(Order.fire_at).limit(30)))


def set_rush(db: Session, order: Order, rush: bool) -> None:
    order.is_rush = rush
    for t in db.scalars(select(KitchenTicket).where(KitchenTicket.order_id == order.id,
                                                    KitchenTicket.status.in_(ACTIVE))):
        t.priority = rush
    notify(db, order.location_id, "kitchen")


# ---------- ticket actions (kitchen screens) ----------
def load_ticket(db: Session, ticket_id: uuid.UUID, location_id: uuid.UUID, *, lock: bool = True) -> KitchenTicket:
    q = select(KitchenTicket).where(KitchenTicket.id == ticket_id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    t = db.scalar(q)
    if t is None or t.location_id != location_id:
        raise NotFound("Ticket not found")
    return t


def _order(db: Session, t: KitchenTicket) -> Order:
    return db.scalar(select(Order).where(Order.id == t.order_id).with_for_update()
                     .execution_options(populate_existing=True))


def start(db: Session, t: KitchenTicket) -> None:
    if t.status == TicketStatus.NEW:
        t.status, t.started_at = TicketStatus.PREPARING, utcnow()
        notify(db, t.location_id, "kitchen")


def toggle_item(db: Session, t: KitchenTicket, item_id: uuid.UUID) -> None:
    if t.status not in ACTIVE:
        raise Conflict("Recall the ticket to change it", code="ticket_closed")
    it = next((i for i in t.items if i.id == item_id), None)
    if it is None:
        raise NotFound("Item not found on this ticket")
    if it.status == TicketItemStatus.VOIDED:
        raise Conflict("Item was voided", code="item_voided")
    if it.status == TicketItemStatus.READY:
        it.status, it.ready_at = TicketItemStatus.NEW, None
    else:
        it.status, it.ready_at = TicketItemStatus.READY, utcnow()
    start(db, t)
    notify(db, t.location_id, "kitchen")


def bump(db: Session, t: KitchenTicket, device_id: uuid.UUID | None) -> None:
    if t.status not in ACTIVE:
        raise Conflict("Ticket is not open", code="ticket_closed")
    ts = utcnow()
    for it in t.items:
        if it.status == TicketItemStatus.NEW:
            it.status, it.ready_at = TicketItemStatus.READY, ts
    t.status, t.done_at, t.bumped_by_device_id = TicketStatus.DONE, ts, device_id
    t.started_at = t.started_at or ts
    order = _order(db, t)
    db.flush()
    _sync_order(db, order)
    notify(db, t.location_id, "kitchen")


def recall(db: Session, t: KitchenTicket) -> None:
    if t.status != TicketStatus.DONE:
        raise Conflict("Only completed tickets can be recalled", code="ticket_not_done")
    t.status, t.done_at = TicketStatus.PREPARING, None
    t.recall_count += 1
    order = _order(db, t)
    order.picked_up_at = None
    db.flush()
    _sync_order(db, order)
    notify(db, t.location_id, "kitchen")


def set_priority(db: Session, t: KitchenTicket, priority: bool) -> None:
    t.priority = priority
    notify(db, t.location_id, "kitchen")


def reprint(db: Session, t: KitchenTicket) -> PrintJob:
    job = _queue_print(db, db.get(KitchenStation, t.station_id) if t.station_id else None, t,
                       PrintJobKind.REPRINT)
    if job is None:
        raise Conflict("This station has no active printer", code="no_printer")
    return job


def active_tickets(db: Session, location_id: uuid.UUID, station_id: uuid.UUID | None) -> list[KitchenTicket]:
    q = select(KitchenTicket).where(KitchenTicket.location_id == location_id, KitchenTicket.status.in_(ACTIVE))
    if station_id:
        q = q.where(KitchenTicket.station_id == station_id)
    return list(db.scalars(q.order_by(KitchenTicket.priority.desc(), KitchenTicket.fired_at)))


def done_tickets(db: Session, location_id: uuid.UUID, station_id: uuid.UUID | None,
                 limit: int = 30) -> list[KitchenTicket]:
    since: datetime = utcnow() - timedelta(hours=12)
    q = select(KitchenTicket).where(KitchenTicket.location_id == location_id,
                                    KitchenTicket.status == TicketStatus.DONE, KitchenTicket.done_at >= since)
    if station_id:
        q = q.where(KitchenTicket.station_id == station_id)
    return list(db.scalars(q.order_by(KitchenTicket.done_at.desc()).limit(limit)))
