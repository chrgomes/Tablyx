"""The raw figures every KPI is calculated from (Phase 7).

``collect`` reads the operational tables (orders, items, payments, refunds, time entries, stock movements, kitchen
tickets) for one or more locations, each over its own business-day window, and adds them up into ``Facts``. Every
dashboard card, report table and export is calculated from ``Facts`` by ``kpis``, so one metric gives one answer
everywhere. Nothing here is stored: the figures are read live.

Rules (documented in docs/phase7a-checklist.md):
* A sale counts on the business day its order **closed**; open and voided orders are not sales.
* Gross sales = item totals before order discounts (``subtotal_cents``); delivery fees, tax and tips are separate.
  Gift cards sold (``gift_card_cents``) are not sales: they are taken out (they count when spent, as the items bought).
* A refund counts on the day it succeeded. Its sales part is the refund × (subtotal − discount) / (total + tip) of
  its order; the rest is tax, fees and tip. Net sales = gross sales − discounts − the sales part of refunds.
* An item's net sales spreads its order's discount over its lines in proportion to their totals.
* Labour = time entries that clocked in during the window × the employee's hourly rate.
* Cost of goods (actual) = recipe usage + waste − count gains − manual additions, from the stock ledger.
* Order accuracy (7b): closed orders with no error — no item voided for an error reason (wrong item entered, made
  incorrectly, quality, long wait) and no remake — over closed orders.
"""
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import Numeric, case, cast, func, select
from sqlalchemy.orm import Session

from app.models import (
    CategoryProduct,
    Employee,
    ItemRemake,
    KitchenSettings,
    KitchenTicket,
    Location,
    Menu,
    MenuCategory,
    Order,
    OrderItem,
    Payment,
    Product,
    RecipeLine,
    Refund,
    Role,
    StockMovement,
    TimeEntry,
    TruckStop,
)
from app.models.enums import (
    ERROR_CODES,
    MovementKind,
    OrderChannel,
    OrderItemStatus,
    OrderStatus,
    PaymentState,
    RefundState,
    SalesClass,
    TicketStatus,
)
from app.modules.analytics.business_day import Hours
from app.core.deps import utcnow
from app.modules.staff.service import worked_seconds

D = Decimal


@dataclass(frozen=True)
class Window:
    location: Location
    start: datetime  # UTC, inclusive
    end: datetime  # UTC, exclusive


@dataclass(frozen=True)
class Filters:
    channels: tuple[OrderChannel, ...] = ()
    employee_id: uuid.UUID | None = None  # the server on the order
    stop_id: uuid.UUID | None = None  # a truck stop (quick service part 2)

    @property
    def any(self) -> bool:
        return bool(self.channels or self.employee_id or self.stop_id)


@dataclass
class Bucket:
    orders: int = 0
    gross: int = 0
    discounts: int = 0
    refunds: int = 0  # sales part of refunds
    tips: int = 0  # kept for the by-stop breakdown

    @property
    def net(self) -> int:
        return self.gross - self.discounts - self.refunds


@dataclass
class ProductRow:
    key: str
    product_id: uuid.UUID | None
    name: str
    sales_class: SalesClass
    category_id: uuid.UUID | None
    category: str
    quantity: int = 0
    gross: int = 0
    net: int = 0
    has_recipe: bool = False


@dataclass
class Facts:
    # sales
    orders: int = 0
    gross: int = 0
    discounts: int = 0
    tax: int = 0
    tips: int = 0
    delivery_fees: int = 0
    gift_cards_sold: int = 0  # value of gift cards sold (not sales)
    guests: int = 0
    orders_with_guests: int = 0
    net_with_guests: int = 0  # gross − discounts of the orders that recorded a guest count
    # refunds, voids
    refunds: int = 0  # money returned (all of it)
    refunds_count: int = 0
    refund_sales: int = 0  # the sales part
    refund_tax: int = 0
    voided_items: int = 0
    voided_items_cents: int = 0
    voided_orders: int = 0
    # breakdowns
    by_channel: dict[str, Bucket] = field(default_factory=lambda: defaultdict(Bucket))
    by_day: dict[str, Bucket] = field(default_factory=lambda: defaultdict(Bucket))  # ISO business day
    by_hour: dict[int, Bucket] = field(default_factory=lambda: defaultdict(Bucket))  # local hour of closing
    by_employee: dict[uuid.UUID, Bucket] = field(default_factory=lambda: defaultdict(Bucket))
    by_location: dict[uuid.UUID, Bucket] = field(default_factory=lambda: defaultdict(Bucket))
    by_stop: dict[uuid.UUID | None, Bucket] = field(default_factory=lambda: defaultdict(Bucket))  # None: no stop
    stop_items: dict[uuid.UUID | None, dict[str, int]] = field(  # item name -> quantity sold at each stop
        default_factory=lambda: defaultdict(lambda: defaultdict(int)))
    products: dict[str, ProductRow] = field(default_factory=dict)
    payments: dict[str, dict[str, int]] = field(default_factory=dict)  # method -> count, amount, tips
    # labour
    labour_hours: float = 0.0
    labour_cents: int = 0
    hours_without_rate: float = 0.0
    employees_without_rate: set[str] = field(default_factory=set)
    labour_by_department: dict[str, dict[str, float]] = field(default_factory=dict)
    # a truck: paid hours and cost split across the stops each shift overlapped (None: time outside any stop)
    labour_by_stop: dict[uuid.UUID | None, dict[str, float]] = field(default_factory=dict)
    # cost of goods (stock ledger)
    usage_cents: int = 0  # recipe usage of everything sold
    waste_cents: int = 0
    count_variance_cents: int = 0  # + = more counted than expected
    adjustment_cents: int = 0
    usage_by_class: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    # kitchen
    tickets_done: int = 0
    ticket_seconds: float = 0.0
    tickets_late: int = 0
    # context
    # accuracy (7b)
    items_sold: int = 0  # quantity on closed orders, not voided
    orders_with_errors: int = 0  # closed orders with an error void or a remake
    remakes: int = 0  # remake events in the period
    remade_quantity: int = 0
    sent_voids: int = 0  # items voided after they were sent
    sent_voids_coded: int = 0  # ... with a reason code

    # marketing (7c)
    marketing_cents: float = 0.0  # monthly spend, prorated to the days in the period
    marketing_missing: set[str] = field(default_factory=set)  # "Location, Month YYYY" without a spend entry
    new_customers: int = 0  # customers whose first closed order fell in the period

    business_days: int = 0  # open days in the period (up to now)
    filtered: bool = False

    @property
    def net(self) -> int:
        return self.gross - self.discounts - self.refund_sales

    @property
    def cogs_cents(self) -> int:
        return self.usage_cents + self.waste_cents - self.count_variance_cents - self.adjustment_cents

    def sales_by_class(self) -> dict[str, int]:
        out = {c.value: 0 for c in SalesClass}
        for p in self.products.values():
            out[p.sales_class.value] += p.net
        return out


# ---------- product classification ----------
@dataclass(frozen=True)
class Catalog:
    """How products are reported: their sales class and their reporting (first) category."""
    classes: dict[uuid.UUID, SalesClass]
    categories: dict[uuid.UUID, tuple[uuid.UUID, str]]
    with_recipe: frozenset[uuid.UUID]

    @classmethod
    def load(cls, db: Session) -> "Catalog":
        links = db.execute(select(CategoryProduct.product_id, MenuCategory.id, MenuCategory.name,
                                  MenuCategory.sales_class).join(MenuCategory, MenuCategory.id ==
                                                                 CategoryProduct.category_id)
                           .join(Menu, Menu.id == MenuCategory.menu_id)
                           .order_by(Menu.sort_order, Menu.name, MenuCategory.sort_order, MenuCategory.name)).all()
        first: dict[uuid.UUID, tuple[uuid.UUID, str, SalesClass]] = {}
        for pid, cid, cname, cclass in links:
            first.setdefault(pid, (cid, cname, cclass))
        classes = {}
        for pid, own in db.execute(select(Product.id, Product.sales_class)).all():
            classes[pid] = own or (first[pid][2] if pid in first else SalesClass.FOOD)
        recipes = frozenset(db.scalars(select(RecipeLine.product_id).where(RecipeLine.product_id.is_not(None))
                                       .distinct()).all())
        return cls(classes, {pid: (c[0], c[1]) for pid, c in first.items()}, recipes)

    def sales_class(self, product_id: uuid.UUID | None) -> SalesClass:
        return self.classes.get(product_id, SalesClass.FOOD) if product_id else SalesClass.FOOD

    def category(self, product_id: uuid.UUID | None) -> tuple[uuid.UUID | None, str]:
        return self.categories.get(product_id, (None, "Uncategorised")) if product_id else (None, "Uncategorised")


# ---------- collection ----------
def _order_filters(q, w: Window, f: Filters):  # noqa: ANN001, ANN202
    q = q.where(Order.location_id == w.location.id)
    if f.channels:
        q = q.where(Order.channel.in_(f.channels))
    if f.employee_id:
        q = q.where(Order.server_employee_id == f.employee_id)
    if f.stop_id:
        q = q.where(Order.truck_stop_id == f.stop_id)
    return q


def _sales(db: Session, w: Window, f: Filters, hours: Hours, out: Facts) -> None:
    rows = db.execute(_order_filters(select(
        Order.closed_at, Order.channel, Order.subtotal_cents, Order.discount_cents, Order.tax_cents, Order.tip_cents,
        Order.delivery_fee_cents, Order.guest_count, Order.server_employee_id, Order.truck_stop_id,
        Order.gift_card_cents,
    ).where(Order.status == OrderStatus.CLOSED, Order.closed_at >= w.start, Order.closed_at < w.end), w, f)).all()
    for closed_at, channel, sub, disc, tax, tip, fee, guests, server, stop, gift in rows:
        out.gift_cards_sold += gift or 0
        sub -= gift or 0  # gift cards are not sales
        out.orders += 1
        out.gross += sub
        out.discounts += disc
        out.tax += tax
        out.tips += tip
        out.delivery_fees += fee or 0
        if guests:
            out.guests += guests
            out.orders_with_guests += 1
            out.net_with_guests += sub - disc
        buckets = [out.by_channel[channel.value], out.by_day[hours.day_of(closed_at).isoformat()],
                   out.by_hour[closed_at.astimezone(hours.tz).hour], out.by_location[w.location.id],
                   out.by_stop[stop]]
        out.by_stop[stop].tips += tip
        if server:
            buckets.append(out.by_employee[server])
        for b in buckets:
            b.orders += 1
            b.gross += sub
            b.discounts += disc


def _items(db: Session, w: Window, f: Filters, cat: Catalog, out: Facts) -> None:
    share = (cast(Order.discount_cents, Numeric) * OrderItem.line_total_cents
             / func.nullif(Order.subtotal_cents - Order.gift_card_cents, 0))
    rows = db.execute(_order_filters(select(
        OrderItem.product_id, func.max(OrderItem.name), func.sum(OrderItem.quantity),
        func.sum(OrderItem.line_total_cents),
        func.sum(OrderItem.line_total_cents - func.coalesce(share, 0)), Order.truck_stop_id,
    ).join(Order, Order.id == OrderItem.order_id).where(
        Order.status == OrderStatus.CLOSED, Order.closed_at >= w.start, Order.closed_at < w.end,
        OrderItem.status != OrderItemStatus.VOIDED, OrderItem.gift_card_id.is_(None)), w, f)
        .group_by(OrderItem.product_id, case((OrderItem.product_id.is_(None), OrderItem.name)),
                  Order.truck_stop_id)).all()
    for pid, name, qty, gross, net, stop in rows:
        out.stop_items[stop][name] += int(qty or 0)
        key = str(pid) if pid else f"name:{name}"
        row = out.products.get(key)
        if row is None:
            cid, cname = cat.category(pid)
            row = out.products[key] = ProductRow(key, pid, name, cat.sales_class(pid), cid, cname,
                                                 has_recipe=pid in cat.with_recipe)
        row.quantity += int(qty or 0)
        row.gross += int(gross or 0)
        row.net += int(D(net or 0).quantize(D(1)))


def _refunds(db: Session, w: Window, f: Filters, hours: Hours, out: Facts) -> None:
    rows = db.execute(_order_filters(select(
        Refund.amount_cents, Refund.succeeded_at, Order.channel, Order.subtotal_cents, Order.discount_cents,
        Order.tax_cents, Order.total_cents, Order.tip_cents, Order.server_employee_id, Order.truck_stop_id,
        Order.gift_card_cents,
    ).join(Order, Order.id == Refund.order_id).where(
        Refund.state == RefundState.SUCCEEDED, Refund.succeeded_at >= w.start, Refund.succeeded_at < w.end),
        w, f)).all()
    for amount, at, channel, sub, disc, tax, total, tip, server, stop, gift in rows:
        sub -= gift or 0  # the gift card part of a refund is not a sales refund
        paid = (total or 0) + (tip or 0)
        sales = int(D(amount) * (sub - disc) / paid) if paid else 0
        out.refunds += amount
        out.refunds_count += 1
        out.refund_sales += sales
        out.refund_tax += int(D(amount) * tax / paid) if paid else 0
        buckets = [out.by_channel[channel.value], out.by_day[hours.day_of(at).isoformat()],
                   out.by_location[w.location.id], out.by_stop[stop]]
        if server:
            buckets.append(out.by_employee[server])
        for b in buckets:
            b.refunds += sales


def _voids(db: Session, w: Window, f: Filters, out: Facts) -> None:
    n, cents = db.execute(_order_filters(select(func.count(), func.coalesce(func.sum(OrderItem.line_total_cents), 0))
                                         .join(Order, Order.id == OrderItem.order_id).where(
        OrderItem.status == OrderItemStatus.VOIDED, OrderItem.sent_at.is_not(None),
        OrderItem.voided_at >= w.start, OrderItem.voided_at < w.end), w, f)
    ).one()
    out.voided_items += n
    out.voided_items_cents += int(cents)
    out.voided_orders += db.scalar(_order_filters(select(func.count()).select_from(Order).where(
        Order.status == OrderStatus.VOIDED, Order.voided_at >= w.start, Order.voided_at < w.end), w, f)) or 0


def _payments(db: Session, w: Window, f: Filters, out: Facts) -> None:
    rows = db.execute(_order_filters(select(Payment.method, func.count(), func.sum(Payment.amount_cents),
                                            func.sum(Payment.tip_cents))
                                     .join(Order, Order.id == Payment.order_id).where(
        Payment.state == PaymentState.SUCCEEDED, Payment.succeeded_at >= w.start, Payment.succeeded_at < w.end), w, f)
        .group_by(Payment.method)).all()
    for method, n, amount, tips in rows:
        acc = out.payments.setdefault(method.value, {"count": 0, "amount_cents": 0, "tips_cents": 0})
        acc["count"] += n
        acc["amount_cents"] += int(amount or 0)
        acc["tips_cents"] += int(tips or 0)


def _labour(db: Session, w: Window, f: Filters, out: Facts) -> None:
    q = select(TimeEntry, Employee.hourly_rate_cents, Employee.first_name, Employee.last_name, Role.department).join(
        Employee, Employee.id == TimeEntry.employee_id).outerjoin(Role, Role.id == TimeEntry.role_id).where(
        TimeEntry.location_id == w.location.id, TimeEntry.clock_in_at >= w.start, TimeEntry.clock_in_at < w.end)
    if f.employee_id:
        q = q.where(TimeEntry.employee_id == f.employee_id)
    entries = db.execute(q).all()
    stops = []
    if w.location.truck_stops and entries:
        first_in = min(e.clock_in_at for e, *_ in entries)
        stops = db.execute(select(TruckStop.id, TruckStop.starts_at, TruckStop.ends_at).where(
            TruckStop.location_id == w.location.id, TruckStop.ends_at > first_in,
            TruckStop.starts_at < w.end + timedelta(days=1))).all()
    for entry, rate, first, last, dept in entries:
        h = worked_seconds(entry) / 3600
        out.labour_hours += h
        cost = int(h * rate) if rate else 0
        if not rate:
            out.hours_without_rate += h
            out.employees_without_rate.add(f"{first} {last}".strip())
        out.labour_cents += cost
        d = out.labour_by_department.setdefault(dept.value if dept else "unassigned", {"hours": 0.0, "cost_cents": 0})
        d["hours"] += h
        d["cost_cents"] += cost
        if w.location.truck_stops:
            _split_by_stop(entry, h, cost, stops, out.labour_by_stop)


def _split_by_stop(entry: TimeEntry, hours: float, cost: int, stops: list, out: dict) -> None:
    """Share a shift's paid hours and cost among the stops it overlapped, by clock time; the rest (driving,
    prep) goes under no stop."""
    start, end = entry.clock_in_at, entry.clock_out_at or utcnow()
    span = (end - start).total_seconds()
    shares: dict[uuid.UUID | None, float] = {}
    if span > 0:
        for sid, s0, s1 in stops:
            overlap = (min(end, s1) - max(start, s0)).total_seconds()
            if overlap > 0:
                shares[sid] = overlap / span
    shares[None] = max(0.0, 1 - sum(shares.values()))
    given = 0
    for i, (sid, share) in enumerate(sorted(shares.items(), key=lambda x: x[0] is None)):
        part = cost - given if i == len(shares) - 1 else round(cost * share)  # cents add up to the shift's cost
        given += part
        acc = out.setdefault(sid, {"hours": 0.0, "cost_cents": 0})
        acc["hours"] += hours * share
        acc["cost_cents"] += part


def _stock(db: Session, w: Window, cat: Catalog, out: Facts) -> None:
    rows = db.execute(select(StockMovement.kind, func.coalesce(func.sum(StockMovement.value_cents), 0)).where(
        StockMovement.location_id == w.location.id, StockMovement.created_at >= w.start,
        StockMovement.created_at < w.end).group_by(StockMovement.kind)).all()
    by = {k: int(v) for k, v in rows}
    out.usage_cents += -(by.get(MovementKind.SALE, 0) + by.get(MovementKind.SALE_RETURN, 0))
    out.waste_cents += -by.get(MovementKind.WASTE, 0)
    out.count_variance_cents += by.get(MovementKind.COUNT, 0)
    out.adjustment_cents += by.get(MovementKind.ADJUSTMENT, 0)
    for pid, value in db.execute(select(OrderItem.product_id, func.sum(StockMovement.value_cents)).join(
            OrderItem, OrderItem.id == StockMovement.order_item_id).where(
            StockMovement.location_id == w.location.id, StockMovement.created_at >= w.start,
            StockMovement.created_at < w.end, StockMovement.kind.in_([MovementKind.SALE, MovementKind.SALE_RETURN]))
            .group_by(OrderItem.product_id)).all():
        out.usage_by_class[cat.sales_class(pid).value] += -int(value or 0)


def _kitchen(db: Session, w: Window, f: Filters, out: Facts) -> None:
    late_after = db.scalar(select(KitchenSettings.late_after_minutes).where(
        KitchenSettings.location_id == w.location.id)) or 12
    secs = func.extract("epoch", KitchenTicket.done_at - KitchenTicket.fired_at)
    q = select(func.count(), func.coalesce(func.sum(secs), 0),
               func.count().filter(secs > late_after * 60)).where(
        KitchenTicket.location_id == w.location.id, KitchenTicket.status == TicketStatus.DONE,
        KitchenTicket.done_at.is_not(None), KitchenTicket.fired_at >= w.start, KitchenTicket.fired_at < w.end)
    if f.channels:
        q = q.where(KitchenTicket.channel.in_(f.channels))
    if f.stop_id:
        q = q.where(KitchenTicket.order_id.in_(select(Order.id).where(Order.truck_stop_id == f.stop_id)))
    n, total, late = db.execute(q).one()
    out.tickets_done += n
    out.ticket_seconds += float(total or 0)
    out.tickets_late += late


def _accuracy(db: Session, w: Window, f: Filters, out: Facts) -> None:
    closed = _order_filters(select(Order.id).where(
        Order.status == OrderStatus.CLOSED, Order.closed_at >= w.start, Order.closed_at < w.end), w, f)
    out.items_sold += int(db.scalar(select(func.coalesce(func.sum(OrderItem.quantity), 0)).where(
        OrderItem.order_id.in_(closed), OrderItem.status != OrderItemStatus.VOIDED)) or 0)
    error_void = select(OrderItem.order_id).where(OrderItem.void_code.in_(list(ERROR_CODES)))
    remade = select(ItemRemake.order_id)
    out.orders_with_errors += db.scalar(select(func.count()).select_from(Order).where(
        Order.id.in_(closed), (Order.id.in_(error_void)) | (Order.id.in_(remade)))) or 0
    rq = _order_filters(select(func.count(), func.coalesce(func.sum(ItemRemake.quantity), 0)).join(
        Order, Order.id == ItemRemake.order_id).where(
        ItemRemake.created_at >= w.start, ItemRemake.created_at < w.end), w, f)
    n, qty = db.execute(rq).one()
    out.remakes += n
    out.remade_quantity += int(qty)
    vq = _order_filters(select(func.count(), func.count(OrderItem.void_code)).join(
        Order, Order.id == OrderItem.order_id).where(
        OrderItem.status == OrderItemStatus.VOIDED, OrderItem.sent_at.is_not(None),
        OrderItem.voided_at >= w.start, OrderItem.voided_at < w.end), w, f)
    a, b = db.execute(vq).one()
    out.sent_voids += a
    out.sent_voids_coded += b


def _marketing(db: Session, w: Window, hours: Hours, out: Facts) -> None:
    """Marketing spend is entered per month: each month counts in proportion to its days in the window."""
    from app.models import MarketingSpend

    if w.end <= w.start:
        return
    first, last = hours.day_of(w.start), hours.day_of(w.end - timedelta(microseconds=1))
    spend = {m: a for m, a in db.execute(select(MarketingSpend.month, MarketingSpend.amount_cents).where(
        MarketingSpend.location_id == w.location.id, MarketingSpend.month >= first.replace(day=1),
        MarketingSpend.month <= last))}
    d = first
    while d <= last:
        month = d.replace(day=1)
        nxt = (month + timedelta(days=32)).replace(day=1)
        upto = min(last, nxt - timedelta(days=1))
        days_in_month = (nxt - month).days
        if month in spend:
            out.marketing_cents += spend[month] * ((upto - d).days + 1) / days_in_month
        else:
            out.marketing_missing.add(f"{w.location.name}, {month.strftime('%B %Y')}")
        d = upto + timedelta(days=1)
    first_orders = (select(Order.customer_id, Order.location_id, Order.closed_at)
                    .where(Order.status == OrderStatus.CLOSED, Order.customer_id.is_not(None))
                    .order_by(Order.customer_id, Order.closed_at).distinct(Order.customer_id).subquery())
    out.new_customers += db.scalar(select(func.count()).select_from(first_orders).where(
        first_orders.c.location_id == w.location.id, first_orders.c.closed_at >= w.start,
        first_orders.c.closed_at < w.end)) or 0


def collect(db: Session, windows: list[Window], f: Filters = Filters(), *, catalog: Catalog | None = None,
            business_days: int = 0) -> Facts:
    cat = catalog or Catalog.load(db)
    out = Facts(business_days=business_days, filtered=f.any)
    for w in windows:
        hours = Hours.of(w.location)
        _sales(db, w, f, hours, out)
        _items(db, w, f, cat, out)
        _refunds(db, w, f, hours, out)
        _voids(db, w, f, out)
        _payments(db, w, f, out)
        _kitchen(db, w, f, out)
        _accuracy(db, w, f, out)
        _labour(db, w, f, out)
        if not f.any:  # the stock ledger and marketing spend are not split by channel or server
            _stock(db, w, cat, out)
            _marketing(db, w, hours, out)
    return out
