"""Cash-only offline mode on one tablet per location (quick service part 3).

* **Kit.** While online, the location's offline tablet downloads a kit: the menu, the tax rates, who may sell,
  receipt details, where each item's kitchen ticket prints, and a block of order numbers of its own. A kit is good
  for 72 hours (``KIT_HOURS``); after that the tablet stops taking new sales until it has synced.
* **Sync.** Sales made offline come back as a list of events in the order they happened: drawer opened, order paid
  in cash, drawer closed. Each event carries the tablet's own id for it, so an upload that is cut off and sent
  again saves nothing twice. Events are saved one by one (each in its own transaction): whatever arrived stays
  saved even if the connection drops halfway.

A sale is never refused for its numbers: the cash has changed hands. If something does not add up (prices that
changed while offline, totals that differ from the server's own calculation, an order number already taken), the
order is saved as the tablet sold it and the difference is written in ``orders.sync_note`` for the owner."""
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import record
from app.core.deps import Ctx, utcnow
from app.core.errors import AppError, Conflict
from app.core.permissions import P
from app.models import (
    CashDrawerSession, DayClose, Device, Employee, KitchenPrinter, Location, Modifier, OfflineKit, OfflineSync, Order,
    Notification, OrderItem, OrderItemModifier, OrderTax, Payment, PaymentEvent, Product, ProductVariant, Restaurant,
    StaffSettings, TaxCategory, TaxRate,
)
from app.models.enums import (
    DeviceRole, DrawerMovementKind, DrawerStatus, FulfillmentStatus, OrderChannel, OrderItemStatus, OrderStatus,
    PaymentMethod, PaymentState, PrinterProtocol,
)
from app.modules.offline.receipts import email_receipt
from app.modules.offline.schemas import (
    DrawerCloseEvent, DrawerOpenEvent, KitIn, OrderEvent, SyncIn, SyncOut, SyncResult,
)

KIT_HOURS = 72  # a tablet must sync at least this often to keep selling offline
BLOCK_SIZE = 300  # order numbers reserved per block
KEEP_BLOCK_IF_LEFT = 100  # a fresh kit keeps the current block while this many numbers are left in it
CLOCK_SKEW = timedelta(minutes=15)  # tolerance for the tablet's clock
SELLER_PERMS = (P.POS_ACCESS, P.ORDERS_CREATE, P.PAYMENTS_TAKE)


# ---------- helpers ----------
def cash_round(cents: int) -> int:
    from app.modules.payments.service import cash_round as rnd

    return rnd(cents)


def revoke_kits(db: Session, device_id: uuid.UUID) -> None:
    """The tablet may no longer sell offline: its kits stop counting (it learns at its next connection)."""
    db.execute(update(OfflineKit).where(OfflineKit.device_id == device_id, OfflineKit.status == "active")
               .values(status="revoked", updated_at=utcnow()))


def reserve_block(db: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, size: int = BLOCK_SIZE) -> tuple[int, int]:
    """Take ``size`` order numbers from the location's counter for one tablet's offline orders."""
    end = db.execute(text(
        "INSERT INTO location_counters (tenant_id, location_id, name, value) VALUES (:t, :l, 'order', :n) "
        "ON CONFLICT (location_id, name) DO UPDATE SET value = location_counters.value + :n RETURNING value"),
        {"t": tenant_id, "l": location_id, "n": size}).scalar_one()
    return end - size + 1, end


def _name(e: Employee) -> str:
    return e.display_name or f"{e.first_name} {e.last_name[:1]}".strip()


def sellers(db: Session, location_id: uuid.UUID) -> list[dict]:
    """Staff who may sell at this location: their id, name and whether they may count the drawer. Their PINs are
    not sent: the tablet keeps its own protected check for each person who signs in on it while online."""
    out = []
    for e in db.scalars(select(Employee).where(Employee.is_active.is_(True), Employee.pin_lookup.is_not(None))
                        .order_by(Employee.first_name)):
        perms = set(e.role.permissions or [])
        if not all(p in perms for p in SELLER_PERMS):
            continue
        if not (e.role.all_locations or location_id in e.location_ids):
            continue
        out.append({"id": e.id, "name": _name(e), "role": e.role.name, "cash_drawer": P.CASH_DRAWER in perms})
    return out


def kitchen_plan(db: Session, location_id: uuid.UUID, device_id: uuid.UUID, product_ids: list[uuid.UUID]) -> dict:
    """Where each item's kitchen ticket goes offline: its station, and the station's printer if it is plugged into
    (or paired with) this tablet. Items routed to "no kitchen" are left out."""
    from app.modules.kitchen import service as kitchen

    resolve = kitchen.resolver(db, location_id)
    printers = {p.id: p for p in db.scalars(select(KitchenPrinter).where(
        KitchenPrinter.location_id == location_id, KitchenPrinter.protocol == PrinterProtocol.TERMINAL,
        KitchenPrinter.relay_device_id == device_id, KitchenPrinter.is_active.is_(True)))}
    stations: dict[uuid.UUID, dict] = {}
    routes: dict[str, uuid.UUID] = {}
    for pid in product_ids:
        st = resolve(pid)
        if st is kitchen._SKIP:
            continue
        stations.setdefault(st.id, {"id": st.id, "name": st.name,
                                    "printer_id": st.printer_id if st.printer_id in printers else None})
        routes[str(pid)] = st.id
    return {
        "stations": list(stations.values()), "routes": routes,
        "printers": [{"id": p.id, "name": p.name, "command_set": p.command_set.value,
                      "paper_width_mm": p.paper_width_mm} for p in printers.values()],
    }


def _rates(db: Session, location_id: uuid.UUID) -> list[dict]:
    rates = db.scalars(select(TaxRate).where(TaxRate.location_id == location_id, TaxRate.is_active.is_(True))
                       .order_by(TaxRate.sort_order)).all()
    return [{"id": str(r.id), "name": r.name, "rate_percent": str(r.rate_percent),
             "category_ids": sorted(str(c.tax_category_id) for c in r.categories)} for r in rates]


def _receipt_business(db: Session, loc: Location) -> dict:
    from app.modules.payments.service import location_settings

    rest = db.get(Restaurant, loc.restaurant_id)
    settings = location_settings(db, loc.id)
    return {
        "business": {"name": rest.name, "legal_name": rest.legal_name, "gst_hst_number": rest.gst_hst_number,
                     "qst_number": rest.qst_number, "phone": loc.phone or rest.phone,
                     "address": [x for x in (loc.address_line1, loc.address_line2,
                                             " ".join(filter(None, (loc.city, loc.province, loc.postal_code))))
                                 if x]},
        "header": settings.receipt_header, "footer": settings.receipt_footer,
        "cash_enabled": settings.cash_enabled,
    }


# ---------- the kit ----------
def check_offline_device(db: Session, device: Device) -> Location:
    loc = db.get(Location, device.location_id)
    if not (loc.offline_cash and loc.counter_mode):
        raise AppError("Offline mode is turned off for this location", code="offline_off")
    if device.role != DeviceRole.POS or not device.offline_enabled:
        raise AppError("This tablet is not the location's offline tablet", code="offline_not_this_device")
    return loc


def issue_kit(ctx: Ctx, body: KitIn) -> dict:
    """Everything the tablet needs to sell cash orders without internet for the next 72 hours."""
    from app.modules.menu.catalog import location_menu
    from app.modules.staff import service as staff

    db, p = ctx.db, ctx.principal
    device = db.get(Device, p.device_id)
    loc = check_offline_device(db, device)
    now = utcnow()
    prev = db.scalar(select(OfflineKit).where(OfflineKit.device_id == device.id, OfflineKit.status == "active")
                     .order_by(OfflineKit.issued_at.desc()).with_for_update())
    if prev is not None and body.next_number is not None and prev.number_start <= body.next_number <= prev.number_end \
            and prev.number_end - body.next_number + 1 >= KEEP_BLOCK_IF_LEFT:
        start, end = body.next_number, prev.number_end  # the current block still has room
    else:
        start, end = reserve_block(db, p.tenant_id, loc.id)
    db.execute(update(OfflineKit).where(OfflineKit.device_id == device.id, OfflineKit.status == "active")
               .values(status="replaced", updated_at=now))
    rates = _rates(db, loc.id)
    kit = OfflineKit(location_id=loc.id, device_id=device.id, issued_by_employee_id=p.employee_id, issued_at=now,
                     valid_until=now + timedelta(hours=KIT_HOURS), number_start=start, number_end=end,
                     status="active", tax_rates=rates)
    db.add(kit)
    db.flush()
    menu = location_menu(db, loc.id)
    drawer = staff.open_session(db, device.id)
    s = db.get(StaffSettings, loc.id)
    record(db, "offline.kit_issued", actor_employee_id=p.employee_id, actor_device_id=device.id, location_id=loc.id,
           entity_type="offline_kit", entity_id=kit.id, data={"number_start": start, "number_end": end}, ip=ctx.ip)
    db.commit()
    return {
        "kit_id": kit.id, "issued_at": kit.issued_at, "valid_until": kit.valid_until, "server_time": now,
        "number_start": start, "number_end": end,
        "location": {"id": loc.id, "name": loc.name, "timezone": loc.timezone, "province": loc.province,
                     "business_type": loc.business_type, "ask_customer_name": loc.ask_customer_name},
        "receipt": _receipt_business(db, loc),
        "menu": menu,
        "tax_rates": rates,
        "kitchen": kitchen_plan(db, loc.id, device.id, [pr["id"] for pr in menu["products"]]),
        "staff": sellers(db, loc.id),
        "drawer": {
            "required": bool(s and s.require_cash_drawer),
            "default_float_cents": s.default_float_cents if s else 20000,
            "open": {"id": drawer.id, "opened_at": drawer.opened_at, "opening_float_cents": drawer.opening_float_cents,
                     "expected_cents": staff.expected_cents(drawer)} if drawer else None,
        },
    }


# ---------- checking a sale ----------
def expected_totals(items: list, rates: list[dict]) -> tuple[int, int, list[dict]]:
    """The server's own calculation for an offline order (same rules as the POS: no discount, no fees)."""
    from app.modules.orders import pricing

    lines = [pricing.Line(i.tax_category_id, i.line_total_cents) for i in items]
    t = pricing.compute(lines, [pricing.Rate(uuid.UUID(r["id"]), r["name"], Decimal(r["rate_percent"]),
                                             frozenset(uuid.UUID(c) for c in r["category_ids"])) for r in rates])
    return t.subtotal_cents, t.tax_cents, [
        {"tax_rate_id": x.rate.id, "name": x.rate.name, "rate_percent": x.rate.rate_percent,
         "taxable_cents": x.taxable_cents, "amount_cents": x.amount_cents} for x in t.taxes]


def _existing_ids(db: Session, model, ids: set) -> set:  # noqa: ANN001
    ids = {i for i in ids if i is not None}
    return set(db.scalars(select(model.id).where(model.id.in_(ids)))) if ids else set()


def _kit_for_number(db: Session, device_id: uuid.UUID, n: int) -> OfflineKit | None:
    return db.scalar(select(OfflineKit).where(OfflineKit.device_id == device_id, OfflineKit.number_start <= n,
                                              OfflineKit.number_end >= n).order_by(OfflineKit.issued_at.desc()))


def _drawer(db: Session, device: Device, session_id: uuid.UUID | None,
            client_id: str | None) -> CashDrawerSession | None:
    if session_id:
        s = db.get(CashDrawerSession, session_id)
    elif client_id:
        s = db.scalar(select(CashDrawerSession).where(CashDrawerSession.client_session_id == client_id))
    else:
        return None
    return s if s is not None and s.device_id == device.id else None


def reopen_days(db: Session, loc: Location, times: list[datetime]) -> None:
    """Late sales change days already closed by the analytics worker: have it measure them again."""
    from app.modules.analytics.business_day import Hours

    h = Hours.of(loc)
    days = {h.day_of(t) for t in times}
    if days:
        db.execute(update(DayClose).where(DayClose.location_id == loc.id, DayClose.business_day.in_(days))
                   .values(final=False))


def _at(ts: datetime, now: datetime) -> datetime:
    return min(ts, now)  # a tablet clock running fast cannot date a sale in the future


# ---------- saving events ----------
def save_order(db: Session, device: Device, loc: Location, ev: OrderEvent, now: datetime) -> SyncResult:
    from app.modules.inventory import service as inventory
    from app.modules.orders import service as orders
    from app.modules.menu.catalog import price_for_location
    from app.modules.payments.service import recompute_order
    from app.modules.staff import service as staff

    res = dict(id=ev.id, type="order")
    existing = db.scalar(select(Order).where(Order.client_order_id == ev.id))
    if existing is not None:
        if existing.location_id != loc.id:
            return SyncResult(**res, status="rejected", code="duplicate_id", message="Order id already used")
        return SyncResult(**res, status="duplicate", order_id=existing.id, order_number=existing.order_number)
    if db.scalar(select(Payment.id).where(Payment.idempotency_key == f"offline:{ev.payment.client_payment_id}")):
        return SyncResult(**res, status="rejected", code="duplicate_payment", message="Payment id already used")

    notes: list[str] = []
    employee = db.get(Employee, ev.employee_id)
    if employee is None:
        notes.append("sold by someone no longer on staff")
    closed_at = _at(ev.closed_at, now)
    opened_at = min(_at(ev.opened_at, now), closed_at)

    kit = _kit_for_number(db, device.id, ev.order_number)
    number = ev.order_number
    taken = db.scalar(select(Order.id).where(Order.location_id == loc.id, Order.order_number == number))
    if kit is None or taken:
        number = reserve_block(db, device.tenant_id, loc.id, 1)[0]
        notes.append(f"renumbered from #{ev.order_number}")
    if kit is None:
        kit = db.scalar(select(OfflineKit).where(OfflineKit.device_id == device.id)
                        .order_by(OfflineKit.issued_at.desc()))
    if kit is not None and closed_at > kit.valid_until + CLOCK_SKEW:
        notes.append("sold after the 72-hour offline limit")

    # what the tablet sold, as it sold it (ids that no longer exist are dropped, names and prices kept)
    products = _existing_ids(db, Product, {i.product_id for i in ev.items})
    variants = _existing_ids(db, ProductVariant, {i.variant_id for i in ev.items})
    modifiers = _existing_ids(db, Modifier, {m.modifier_id for i in ev.items for m in i.modifiers})
    categories = _existing_ids(db, TaxCategory, {i.tax_category_id for i in ev.items})
    price_changed = lines_off = False
    from app.modules.stops import service as stops

    sold_at = stops.covering(db, loc.id, closed_at) if stops.enabled(loc) else None
    stop_prices = stops.prices_at(db, sold_at)  # a truck: prices at the stop the sale was made at
    items = []
    for it in ev.items:
        tax_category = it.tax_category_id
        if tax_category not in categories:
            prod = db.get(Product, it.product_id) if it.product_id in products else None
            if prod is None:
                return SyncResult(**res, status="rejected", code="unknown_tax_category",
                                  message=f"{it.name}: its tax category no longer exists")
            tax_category = prod.tax_category_id
        mods_cents = sum(m.price_delta_cents for m in it.modifiers)
        if it.line_total_cents != max(it.unit_price_cents + mods_cents, 0) * it.quantity:
            lines_off = True
        if it.product_id in products:
            priced = price_for_location(db.get(Product, it.product_id), loc.id, stop_prices)
            now_price = None
            if priced is not None:
                now_price = next((priced.variant_price(v) for v in priced.variants if v.id == it.variant_id),
                                 priced.price_cents)
            if now_price is not None and now_price != it.unit_price_cents:
                price_changed = True
        item = OrderItem(
            product_id=it.product_id if it.product_id in products else None,
            variant_id=it.variant_id if it.variant_id in variants else None, tax_category_id=tax_category,
            name=it.name, variant_name=it.variant_name, unit_price_cents=it.unit_price_cents,
            modifiers_cents=mods_cents, quantity=it.quantity, line_total_cents=it.line_total_cents, notes=it.notes,
            status=OrderItemStatus.SENT, sent_at=closed_at, added_by_employee_id=employee.id if employee else None)
        item.modifiers = [OrderItemModifier(modifier_id=m.modifier_id if m.modifier_id in modifiers else None,
                                            group_name=m.group_name, name=m.name, price_delta_cents=m.price_delta_cents)
                          for m in it.modifiers]
        known = [db.get(Modifier, m.modifier_id) for m in item.modifiers if m.modifier_id]
        item.components = orders.deal_components(it.name, [m for m in known if m is not None], it.quantity)
        items.append(item)
    if price_changed:
        notes.append("prices changed while offline; sold at the tablet's prices")
    if lines_off:
        notes.append("item totals do not add up")

    subtotal, tax, taxes = expected_totals(items, kit.tax_rates if kit else _rates(db, loc.id))
    if (subtotal, tax, subtotal + tax) != (ev.subtotal_cents, ev.tax_cents, ev.total_cents):
        notes.append(f"totals differ from Tablyx's calculation ({subtotal + tax} cents); kept the tablet's")
        taxes = [t.model_dump() for t in ev.taxes]
    pay = ev.payment
    due = pay.amount_cents + pay.rounding_cents
    if (pay.amount_cents != ev.total_cents or pay.rounding_cents != cash_round(ev.total_cents) - ev.total_cents
            or pay.tendered_cents < due or pay.change_cents != pay.tendered_cents - due):
        notes.append("cash amounts do not add up")

    staff_id = employee.id if employee else None
    order = Order(
        location_id=loc.id, order_number=number, client_order_id=ev.id, channel=OrderChannel.TAKEOUT,
        status=OrderStatus.CLOSED, customer_name=ev.customer_name, dine_option=ev.dine_option, notes=ev.notes,
        server_employee_id=staff_id, created_by_employee_id=staff_id, device_id=device.id,
        subtotal_cents=ev.subtotal_cents, discount_cents=0, tax_cents=ev.tax_cents, total_cents=ev.total_cents,
        fulfillment_status=FulfillmentStatus.PICKED_UP, picked_up_at=closed_at,
        opened_at=opened_at, closed_at=closed_at, offline_kit_id=kit.id if kit else None, synced_at=now,
        sync_note="; ".join(notes)[:200] or None)
    if ev.receipt_token:  # the QR receipt the customer took finds this order from now on
        from app.modules.offline.receipts import receipt_hash

        order.receipt_hash = receipt_hash(ev.receipt_token)
    from app.modules.stops.service import stamp

    stamp(db, order, closed_at)  # the truck stop it was sold at
    order.items = items
    order.taxes = [OrderTax(tax_rate_id=t["tax_rate_id"] if t["tax_rate_id"] and _rate_exists(db, t["tax_rate_id"])
                            else None, name=t["name"], rate_percent=t["rate_percent"],
                            taxable_cents=t["taxable_cents"], amount_cents=t["amount_cents"]) for t in taxes]
    db.add(order)
    db.flush()
    payment = Payment(
        order_id=order.id, location_id=loc.id, method=PaymentMethod.CASH, state=PaymentState.SUCCEEDED,
        currency="cad", amount_cents=pay.amount_cents, tip_cents=0, rounding_cents=pay.rounding_cents,
        tendered_cents=pay.tendered_cents, change_cents=pay.change_cents,
        idempotency_key=f"offline:{pay.client_payment_id}", employee_id=staff_id, device_id=device.id,
        succeeded_at=closed_at, synced_at=now, created_at=closed_at)
    db.add(payment)
    db.flush()
    for kind, state in (("payment.created", PaymentState.PENDING), ("payment.succeeded", PaymentState.SUCCEEDED)):
        db.add(PaymentEvent(payment_id=payment.id, kind=kind, state_from=None if state == PaymentState.PENDING
                            else PaymentState.PENDING.value, state_to=state.value, amount_cents=payment.charged_cents,
                            source="offline", employee_id=staff_id,
                            data={"tendered_cents": pay.tendered_cents, "change_cents": pay.change_cents,
                                  "rounding_cents": pay.rounding_cents, "sold_at": closed_at.isoformat()}))
    recompute_order(db, order)

    drawer = _drawer(db, device, ev.drawer_session_id, ev.drawer_client_id)
    if drawer is not None and drawer.status == DrawerStatus.OPEN and payment.cash_cents:
        m = staff.add_movement(db, drawer, DrawerMovementKind.CASH_SALE, payment.cash_cents, employee_id=staff_id,
                               payment_id=payment.id)
        m.created_at = closed_at
    elif ev.drawer_session_id or ev.drawer_client_id:
        order.sync_note = "; ".join([*notes, "its cash drawer was not found or already closed"])[:200]
    inventory.deduct_for_fire(db, order, items)  # stock catches up now
    record(db, "order.synced_offline", tenant_id=device.tenant_id, actor_employee_id=staff_id,
           actor_device_id=device.id, location_id=loc.id, entity_type="order", entity_id=order.id,
           data={"order_number": number, "total_cents": order.total_cents, "sold_at": closed_at.isoformat(),
                 **({"note": order.sync_note} if order.sync_note else {})})
    reopen_days(db, loc, [closed_at])
    return SyncResult(**res, status="saved", order_id=order.id, order_number=number, note=order.sync_note)


def _rate_exists(db: Session, rate_id) -> bool:  # noqa: ANN001
    return db.get(TaxRate, rate_id) is not None


def open_drawer(db: Session, device: Device, ev: DrawerOpenEvent, now: datetime) -> SyncResult:
    res = dict(id=ev.id, type="drawer_open")
    existing = db.scalar(select(CashDrawerSession).where(CashDrawerSession.client_session_id == ev.id))
    if existing is not None:
        if existing.device_id != device.id:
            return SyncResult(**res, status="rejected", code="duplicate_id", message="Drawer id already used")
        return SyncResult(**res, status="duplicate", drawer_session_id=existing.id)
    from app.modules.staff import service as staff

    if staff.open_session(db, device.id, lock=True) is not None:
        return SyncResult(**res, status="rejected", code="drawer_open",
                          message="This till already has an open drawer in Tablyx; close it in the back office")
    employee = db.get(Employee, ev.employee_id)
    s = CashDrawerSession(location_id=device.location_id, device_id=device.id, device_name=device.name,
                          opened_by_employee_id=employee.id if employee else None, opened_at=_at(ev.opened_at, now),
                          opening_float_cents=ev.opening_float_cents, status=DrawerStatus.OPEN,
                          client_session_id=ev.id)
    db.add(s)
    db.flush()
    record(db, "cash_drawer.opened", tenant_id=device.tenant_id, actor_employee_id=s.opened_by_employee_id,
           actor_device_id=device.id, location_id=device.location_id, entity_type="cash_drawer", entity_id=s.id,
           data={"opening_float_cents": ev.opening_float_cents, "source": "offline"})
    return SyncResult(**res, status="saved", drawer_session_id=s.id)


def close_drawer(db: Session, device: Device, ev: DrawerCloseEvent, now: datetime) -> SyncResult:
    from app.modules.staff import service as staff

    res = dict(id=ev.id, type="drawer_close")
    s = _drawer(db, device, ev.drawer_session_id, ev.drawer_client_id)
    if s is None:
        return SyncResult(**res, status="rejected", code="drawer_not_found", message="That cash drawer was not found")
    if s.status == DrawerStatus.CLOSED:
        return SyncResult(**res, status="duplicate", drawer_session_id=s.id)
    counted = ev.counted_cents
    if ev.count_detail:
        try:
            counted = staff.count_total(ev.count_detail)
        except AppError:
            return SyncResult(**res, status="rejected", code="invalid_count", message="The count is not valid")
    employee = db.get(Employee, ev.employee_id)
    staff.close_drawer(db, s, counted, employee_id=employee.id if employee else None, detail=ev.count_detail,
                       notes=ev.notes)
    s.closed_at = max(_at(ev.closed_at, now), s.opened_at)
    record(db, "cash_drawer.closed", tenant_id=device.tenant_id, actor_employee_id=s.closed_by_employee_id,
           actor_device_id=device.id, location_id=device.location_id, entity_type="cash_drawer", entity_id=s.id,
           data={"counted_cents": counted, "expected_cents": s.expected_cents,
                 "over_short_cents": s.over_short_cents, "source": "offline"})
    return SyncResult(**res, status="saved", drawer_session_id=s.id)


def sync(db: Session, device: Device, body: SyncIn, ip: str | None) -> SyncOut:
    """Save a tablet's offline events in order, one transaction each."""
    kit = db.get(OfflineKit, body.kit_id)
    if kit is None or kit.device_id != device.id:
        raise Conflict("This offline kit does not belong to this tablet", code="offline_kit_unknown")
    loc = db.get(Location, device.location_id)
    results: list[SyncResult] = []
    handlers = {"order": lambda ev, now: save_order(db, device, loc, ev, now),
                "drawer_open": lambda ev, now: open_drawer(db, device, ev, now),
                "drawer_close": lambda ev, now: close_drawer(db, device, ev, now),
                "receipt_email": lambda ev, now: email_receipt(db, device, loc, ev, now)}
    for ev in body.events:
        now = utcnow()
        try:
            r = handlers[ev.type](ev, now)
            if r.status == "rejected":
                db.rollback()
            else:
                db.commit()
        except IntegrityError:  # the same event arrived twice at once: the other upload saved it
            db.rollback()
            r = SyncResult(id=ev.id, type=ev.type, status="rejected", code="retry", message="Try again")
        results.append(r)
    counts = {k: sum(1 for r in results if r.status == k) for k in ("saved", "duplicate", "rejected")}
    kit = db.get(OfflineKit, body.kit_id)
    kit.last_sync_at = utcnow()
    db.add(OfflineSync(location_id=loc.id, device_id=device.id, kit_id=kit.id, events=len(results),
                       saved=counts["saved"], duplicates=counts["duplicate"], rejected=counts["rejected"],
                       details=[{"id": r.id, "type": r.type, "code": r.code, "message": r.message}
                                for r in results if r.status == "rejected"] or None))
    if counts["saved"]:
        record(db, "offline.synced", tenant_id=device.tenant_id, actor_device_id=device.id, location_id=loc.id,
               entity_type="offline_kit", entity_id=kit.id, data=counts, ip=ip)
    db.commit()
    return SyncOut(results=results, saved=counts["saved"], duplicates=counts["duplicate"],
                   rejected=counts["rejected"])


def status(db: Session, location_id: uuid.UUID) -> dict:
    dev = db.scalar(select(Device).where(Device.location_id == location_id, Device.offline_enabled.is_(True)))
    kit = db.scalar(select(OfflineKit).where(OfflineKit.device_id == dev.id).order_by(OfflineKit.issued_at.desc())) \
        if dev else None
    syncs = db.scalars(select(OfflineSync).where(OfflineSync.location_id == location_id)
                       .order_by(OfflineSync.received_at.desc()).limit(10)).all()
    n = db.scalar(select(func.count()).select_from(Order).where(
        Order.location_id == location_id, Order.offline_kit_id.is_not(None),
        Order.synced_at >= utcnow() - timedelta(days=7)))
    return {
        "device_id": dev.id if dev else None, "device_name": dev.name if dev else None,
        "kit_issued_at": kit.issued_at if kit else None, "kit_valid_until": kit.valid_until if kit else None,
        "number_start": kit.number_start if kit else None, "number_end": kit.number_end if kit else None,
        "last_sync_at": max((x.received_at for x in syncs), default=None), "offline_orders_7d": n or 0,
        "recent_syncs": [{"received_at": x.received_at, "events": x.events, "saved": x.saved,
                          "duplicates": x.duplicates, "rejected": x.rejected, "details": x.details} for x in syncs],
        "flagged_orders": db.scalars(select(Order).where(
            Order.location_id == location_id, Order.offline_kit_id.is_not(None), Order.sync_note.is_not(None),
            Order.synced_at >= utcnow() - timedelta(days=30)).order_by(Order.synced_at.desc()).limit(50)).all(),
        "receipt_emails": [
            {"id": n.id, "order_number": num, "to_address": n.to_address, "status": n.status.value, "error": n.error,
             "created_at": n.created_at, "sent_at": n.sent_at}
            for n, num in db.execute(
                select(Notification, Order.order_number).outerjoin(Order, Order.id == Notification.order_id)
                .where(Notification.location_id == location_id, Notification.kind == "receipt")
                .order_by(Notification.created_at.desc()).limit(50)).all()],
    }
