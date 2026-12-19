"""Customer analytics (Phase 7d, addendum section 11): new and returning customers, repeat rate, retention, visit
frequency, spend, spend to date, loyalty participation and redemption, and promo code use. Needs
``analytics.customers``.

Only orders with a customer attached can be counted (online, QR, catering and POS orders where the server looked the
customer up); the share of orders with a customer is shown as the data's completeness. Spend is the order's items
after discounts (before tax and tips, refunds not taken off). Satisfaction, reviews and complaints are not recorded
by Tablyx yet and are shown as not tracked."""
import uuid
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import func, select

from app.core.deps import Ctx
from app.core.permissions import P
from app.models import Customer, LoyaltyAccount, LoyaltyEvent, Order, PromoCode, PromoRedemption
from app.models.enums import LoyaltyEventKind, OrderStatus
from app.modules.analytics.business_day import Hours
from app.modules.analytics.facts import Window
from app.modules.analytics.operations import col, fig, table
from app.modules.analytics.service import Run, _windows

NOT_TRACKED = "Not tracked: Tablyx does not collect customer feedback yet"


def _orders(db, wins: list[Window], channels) -> list[tuple]:  # noqa: ANN001
    """(order id, customer id or None, closed_at, spend, location) of closed orders in the windows."""
    out = []
    for w in wins:
        q = select(Order.id, Order.customer_id, Order.closed_at, Order.subtotal_cents - Order.discount_cents).where(
            Order.location_id == w.location.id, Order.status == OrderStatus.CLOSED, Order.closed_at >= w.start,
            Order.closed_at < w.end)
        if channels:
            q = q.where(Order.channel.in_(channels))
        out.extend((*row, w.location) for row in db.execute(q).all())
    return out


def _pct(a: float, b: float) -> float | None:
    return round(a / b * 100, 1) if b else None


def report(ctx: Ctx, r: Run) -> dict:
    ctx.principal.require(P.ANALYTICS_CUSTOMERS)
    db = ctx.db
    wins = _windows(r.locations, r.period, now=r.generated_at)[0]
    orders = _orders(db, wins, r.query.channels)
    with_customer = [o for o in orders if o[1]]
    visits: dict[uuid.UUID, int] = defaultdict(int)
    spend: dict[uuid.UUID, int] = defaultdict(int)
    for _oid, cid, _at, s, _loc in with_customer:
        visits[cid] += 1
        spend[cid] += s
    customers = set(visits)
    n = len(customers)
    # first paid order ever (any location): new in the period if it falls in one of the windows
    first = {}
    if customers:
        first = dict(db.execute(select(Order.customer_id, func.min(Order.closed_at)).where(
            Order.customer_id.in_(list(customers)), Order.status == OrderStatus.CLOSED)
            .group_by(Order.customer_id)).all())
    new = {c for c in customers if any(w.start <= first[c] < w.end for w in wins)}
    returning = customers - new
    repeat = sum(1 for c in customers if visits[c] >= 2)
    # retention: customers of the comparison period who came back in this one
    retained = prev_n = None
    if r.compare:
        pw = _windows(r.locations, r.compare, now=r.generated_at)[0]
        prev_customers = {o[1] for o in _orders(db, pw, r.query.channels) if o[1]}
        prev_n = len(prev_customers)
        retained = len(prev_customers & customers)
    # spend to date, all locations
    lifetime = {}
    if customers:
        lifetime = dict(db.execute(select(Order.customer_id, func.sum(Order.subtotal_cents - Order.discount_cents))
                                   .where(Order.customer_id.in_(list(customers)), Order.status == OrderStatus.CLOSED)
                                   .group_by(Order.customer_id)).all())
    # loyalty
    members = set()
    if customers:
        members = set(db.scalars(select(LoyaltyAccount.customer_id).where(
            LoyaltyAccount.customer_id.in_(list(customers)), LoyaltyAccount.lifetime_stamps > 0)))
    earned = redeemed = 0
    for w in wins:
        for kind, cnt, rewards in db.execute(select(LoyaltyEvent.kind, func.count(), func.sum(LoyaltyEvent.rewards))
                                             .where(LoyaltyEvent.location_id == w.location.id,
                                                    LoyaltyEvent.created_at >= w.start,
                                                    LoyaltyEvent.created_at < w.end)
                                             .group_by(LoyaltyEvent.kind)).all():
            if kind == LoyaltyEventKind.EARN:
                earned += int(rewards or 0)
            elif kind == LoyaltyEventKind.REDEEM:
                redeemed += cnt
            elif kind == LoyaltyEventKind.RELEASE:
                redeemed -= cnt
    # promo codes
    ids = [o[0] for o in orders]
    by_id = {o[0]: o for o in orders}
    promo_rows: dict[str, dict] = {}
    if ids:
        for oid, code, disc in db.execute(select(PromoRedemption.order_id, PromoCode.code,
                                                 PromoRedemption.discount_cents)
                                          .join(PromoCode, PromoCode.id == PromoRedemption.promo_code_id)
                                          .where(PromoRedemption.order_id.in_(ids),
                                                 PromoRedemption.released_at.is_(None))).all():
            x = promo_rows.setdefault(code, {"code": code, "orders": 0, "discount_cents": 0, "spend_cents": 0,
                                             "new_customers": 0})
            x["orders"] += 1
            x["discount_cents"] += disc
            x["spend_cents"] += by_id[oid][3]
            x["new_customers"] += by_id[oid][1] in new and first.get(by_id[oid][1]) == by_id[oid][2]
    promo_orders = sum(x["orders"] for x in promo_rows.values())
    total_spend = sum(spend.values())

    # by week: new vs returning customers
    weeks: dict[str, dict] = {}
    for _oid, cid, at, _s, loc in sorted(with_customer, key=lambda o: o[2]):
        day = Hours.of(loc).day_of(at)
        wk = (day - timedelta(days=day.weekday())).isoformat()
        x = weeks.setdefault(wk, {"week": wk, "customers": set(), "new": set()})
        x["customers"].add(cid)
        if cid in new and first[cid] == at:
            x["new"].add(cid)
    week_rows = [{"week": k, "customers": len(v["customers"]), "new": len(v["new"]),
                  "returning": len(v["customers"] - v["new"])} for k, v in sorted(weeks.items())]
    bands = [("1 visit", 1, 1), ("2 visits", 2, 2), ("3–4 visits", 3, 4), ("5 or more", 5, 10 ** 9)]
    freq_rows = []
    for label, lo, hi in bands:
        cs = [c for c in customers if lo <= visits[c] <= hi]
        freq_rows.append({"visits": label, "customers": len(cs), "share_percent": _pct(len(cs), n),
                          "spend_cents": sum(spend[c] for c in cs),
                          "spend_share_percent": _pct(sum(spend[c] for c in cs), total_spend)})
    names = {}
    top = sorted(customers, key=lambda c: -spend[c])[:20]
    if top:
        names = {c.id: f"{c.first_name} {(c.last_name or '')[:1]}".strip() for c in
                 db.scalars(select(Customer).where(Customer.id.in_(top)))}
    top_rows = [{"customer": names.get(c, "Customer"), "visits": visits[c], "spend_cents": spend[c],
                 "lifetime_cents": int(lifetime.get(c) or 0), "status": "New" if c in new else "Returning",
                 "loyalty": "Yes" if c in members else "No"} for c in top]

    out = {**r.meta(), "totals": r.cards(["new_customers", "customer_acquisition_cost", "transactions",
                                          "average_transaction"])}
    attached = _pct(len(with_customer), len(orders))
    out["summary"] = [
        fig("Customers", n, "count", "With at least one paid order in the period", key="customers"),
        fig("New customers", len(new), "count", "First paid order ever (any location) in this period", key="new"),
        fig("Returning customers", len(returning), "count", key="returning"),
        fig("Repeat customer rate", _pct(repeat, n), "percent", "Customers with 2 or more orders in the period",
            key="repeat_rate"),
        fig("Retention rate", _pct(retained or 0, prev_n or 0) if prev_n else None, "percent",
            (f"{retained} of {prev_n} customers from the comparison period came back" if prev_n else
             "Needs a comparison period with customers"), key="retention_rate"),
        fig("Visits per customer", round(len(with_customer) / n, 2) if n else None, "count", key="visit_frequency"),
        fig("Average customer spend", round(total_spend / n) if n else None, "cents",
            "Items after discounts, per customer, in the period", key="average_spend"),
        fig("Spend to date per customer", round(sum(int(lifetime.get(c) or 0) for c in customers) / n) if n
            else None, "cents", "Historical lifetime value: all paid orders so far, all locations. Not a prediction",
            key="lifetime_value"),
        fig("Loyalty participation", _pct(len(members & customers), n), "percent",
            "Customers with stamps on a loyalty card", key="loyalty_participation"),
        fig("Loyalty redemption rate", _pct(redeemed, earned), "percent",
            f"{redeemed} rewards redeemed ÷ {earned} earned in the period", key="loyalty_redemption"),
        fig("Promo code use", _pct(promo_orders, len(orders)), "percent",
            "Orders using a promo code. Conversion needs promotion views, which are not tracked",
            key="promo_use"),
        fig("Orders with a customer", attached, "percent",
            "Data completeness: customer figures cover only these orders", key="completeness"),
        fig("Customer satisfaction", None, "percent", NOT_TRACKED, key="satisfaction"),
        fig("Average review rating", None, "count", NOT_TRACKED, key="review_rating"),
        fig("Complaint rate", None, "percent", NOT_TRACKED, key="complaint_rate"),
    ]
    note = None
    if attached is not None and attached < 50:
        note = f"Only {attached}% of orders have a customer attached; customer figures describe those orders only."
    out["note"] = note
    out["tables"] = [
        table("weeks", "New and returning customers by week", [
            col("week", "Week of", "date"), col("customers", "Customers", "count"), col("new", "New", "count"),
            col("returning", "Returning", "count")], week_rows),
        table("frequency", "Visit frequency", [
            col("visits", "Visits in the period"), col("customers", "Customers", "count"),
            col("share_percent", "Share of customers", "percent"), col("spend_cents", "Spend", "cents"),
            col("spend_share_percent", "Share of spend", "percent")], freq_rows),
        table("top", "Top customers by spend", [
            col("customer", "Customer"), col("status", "New or returning"), col("visits", "Visits", "count"),
            col("spend_cents", "Spend in period", "cents"), col("lifetime_cents", "Spend to date", "cents"),
            col("loyalty", "Loyalty member")], top_rows, "First name and last initial only."),
        table("promos", "Promo codes", [
            col("code", "Code"), col("orders", "Orders", "count"), col("discount_cents", "Discount", "cents"),
            col("spend_cents", "Spend after discount", "cents"),
            col("new_customers", "First orders", "count")], sorted(promo_rows.values(), key=lambda x: -x["orders"]),
            "Codes used on paid orders in the period."),
    ]
    return out
