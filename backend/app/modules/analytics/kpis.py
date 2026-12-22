"""KPI definitions (Phase 7): each metric is defined once here, with its formula, unit, which direction is good, the
permission it needs and how complete its source data is. Dashboards, report tables and exports all use these."""
from collections.abc import Callable
from dataclasses import dataclass

from app.core.permissions import P
from app.modules.analytics.facts import Facts

FILTERED_NOTE = "Not available with a channel or server filter: costs and labour are not recorded per channel."


def _pct(a: float | int | None, b: float | int | None) -> float | None:
    if a is None or not b:
        return None
    return round(a / b * 100, 1)


def _div(a: float | int, b: float | int) -> float | None:
    return a / b if b else None


@dataclass(frozen=True)
class Kpi:
    key: str
    label: str
    unit: str  # cents | count | percent | minutes | hours
    better: str | None  # "up", "down", or None when neither is better
    explanation: str
    value: Callable[[Facts], float | int | None]
    permission: P | None = None
    # (percent of the inputs present, note) — None when the data is complete or the KPI needs no extra inputs
    completeness: Callable[[Facts], tuple[float | None, str | None]] | None = None
    tracked: bool = True  # False: the platform does not record the data yet
    unfiltered_only: bool = False  # hidden when a channel or server filter is applied
    drill: str | None = None  # the admin page that lists the records behind it


def _guests(f: Facts):  # noqa: ANN202
    if not f.orders:
        return None, None
    share = round(f.orders_with_guests / f.orders * 100, 1)
    return (share, f"{f.orders - f.orders_with_guests} of {f.orders} orders have no guest count"
            if share < 100 else None)


def _labour_data(f: Facts):  # noqa: ANN202
    if not f.labour_hours:
        return (None, "No time-clock hours in this period") if f.net else (None, None)
    share = round((f.labour_hours - f.hours_without_rate) / f.labour_hours * 100, 1)
    names = ", ".join(sorted(f.employees_without_rate)[:5])
    return (share, f"No hourly rate for {names}" if share < 100 else None)


def _recipes(f: Facts):  # noqa: ANN202
    food = [p for p in f.products.values() if p.sales_class.value == "food"]
    total = sum(p.net for p in food)
    if not total:
        return None, None
    share = round(sum(p.net for p in food if p.has_recipe) / total * 100, 1)
    return (share, f"{sum(1 for p in food if not p.has_recipe)} food items sold have no recipe"
            if share < 100 else None)


def _food_cost(f: Facts) -> float | None:
    return _pct(f.usage_by_class.get("food", 0), f.sales_by_class()["food"])


def _cogs_data(f: Facts):  # noqa: ANN202
    r = _recipes(f)
    return r if r[0] is not None and r[0] < 100 else (None, None)


def _prime_data(f: Facts):  # noqa: ANN202
    a, b = _recipes(f), _labour_data(f)
    shares = [x for x in (a[0], b[0]) if x is not None]
    notes = [x for x in (a[1], b[1]) if x]
    return (min(shares) if shares else None, "; ".join(notes) or None)


def _void_codes(f: Facts):  # noqa: ANN202
    if not f.sent_voids:
        return None, None
    share = round(f.sent_voids_coded / f.sent_voids * 100, 1)
    missing = f.sent_voids - f.sent_voids_coded
    text = "1 voided item has no reason code" if missing == 1 else f"{missing} voided items have no reason code"
    return share, (text if share < 100 else None)


def _marketing_data(f: Facts):  # noqa: ANN202
    if not f.marketing_missing:
        return None, None
    names = "; ".join(sorted(f.marketing_missing)[:3])
    return None, f"No marketing spend entered for {names}"


KPIS: dict[str, Kpi] = {k.key: k for k in [
    # ----- primary cards -----
    Kpi("gross_sales", "Gross sales", "cents", "up",
        "Item sales before discounts, refunds, tax, tips and delivery fees, on orders closed in the period.",
        lambda f: f.gross, drill="/admin/orders"),
    Kpi("net_sales", "Net sales", "cents", "up",
        "Gross sales minus discounts and the sales part of refunds. Tax, tips and delivery fees are not sales.",
        lambda f: f.net, drill="/admin/orders"),
    Kpi("transactions", "Transactions", "count", "up", "Orders closed in the period (voided orders are not counted).",
        lambda f: f.orders, drill="/admin/orders"),
    Kpi("guests", "Guests", "count", "up", "Guests recorded on closed orders. The POS guest count is optional.",
        lambda f: f.guests, completeness=_guests),
    Kpi("average_transaction", "Average transaction", "cents", "up", "Net sales ÷ transactions.",
        lambda f: _div(f.net, f.orders)),
    Kpi("average_per_guest", "Average spend per guest", "cents", "up",
        "Net sales of orders with a guest count ÷ their guests. Orders without a count are left out.",
        lambda f: _div(f.net_with_guests, f.guests), completeness=_guests),
    Kpi("food_cost_percent", "Food cost %", "percent", "down",
        "(Recipe cost of food items sold ÷ food sales) × 100. Theoretical cost from recipes at weighted-average "
        "cost; an operational estimate, not an accounting figure.",
        _food_cost, permission=P.ANALYTICS_FINANCIAL, completeness=_recipes, unfiltered_only=True,
        drill="/admin/inventory"),
    Kpi("labour_cost_percent", "Labour cost %", "percent", "down",
        "(Labour cost ÷ net sales) × 100. Labour cost = hours on the time clock × hourly rate, before payroll "
        "taxes and benefits.",
        lambda f: _pct(f.labour_cents, f.net) if f.labour_hours else None, permission=P.ANALYTICS_FINANCIAL,
        completeness=_labour_data,
        unfiltered_only=True, drill="/admin/staff"),
    Kpi("prime_cost_percent", "Prime cost %", "percent", "down",
        "((Cost of goods sold + labour cost) ÷ net sales) × 100. An operational estimate.",
        lambda f: _pct(f.cogs_cents + f.labour_cents, f.net) if f.labour_hours else None,
        permission=P.ANALYTICS_FINANCIAL, completeness=_prime_data, unfiltered_only=True),
    Kpi("gross_profit", "Gross profit (estimate)", "cents", "up",
        "Net sales − cost of goods sold. Cost of goods = recipe usage + waste ± stock count and manual "
        "corrections. Operating expenses are not recorded, so this is not net profit.",
        lambda f: f.net - f.cogs_cents, permission=P.ANALYTICS_FINANCIAL, completeness=_cogs_data,
        unfiltered_only=True),
    Kpi("average_ticket_minutes", "Average kitchen ticket time", "minutes", "down",
        "Minutes from a ticket reaching the kitchen to being bumped as done, over tickets completed in the period.",
        lambda f: round(f.ticket_seconds / f.tickets_done / 60, 1) if f.tickets_done else None,
        drill="/admin/kitchen-performance"),
    Kpi("order_accuracy", "Order accuracy", "percent", "up",
        "Closed orders with no error ÷ closed orders × 100. An error is an item voided as wrong item entered, made "
        "incorrectly, quality or long wait, or an item remade.",
        lambda f: round((f.orders - f.orders_with_errors) / f.orders * 100, 1) if f.orders else None,
        completeness=_void_codes, drill="/admin/orders"),
    # ----- secondary (report tables) -----
    Kpi("tax", "Tax collected", "cents", None, "Sales tax on orders closed in the period, before tax refunded.",
        lambda f: f.tax),
    Kpi("tax_refunded", "Tax refunded", "cents", None, "The tax part of refunds in the period.",
        lambda f: f.refund_tax),
    Kpi("tips", "Tips", "cents", None, "Tips on orders closed in the period.", lambda f: f.tips),
    Kpi("delivery_fees", "Delivery fees", "cents", None, "Delivery fees charged on closed orders.",
        lambda f: f.delivery_fees),
    Kpi("gift_cards_sold", "Gift cards sold", "cents", None,
        "Value of gift cards sold on closed orders. Not sales: they count when spent.", lambda f: f.gift_cards_sold),
    Kpi("discounts", "Discounts", "cents", "down", "Order discounts, promo codes and loyalty rewards.",
        lambda f: f.discounts),
    Kpi("refunds", "Refunds", "cents", "down", "Money returned to customers in the period (sales, tax and tips).",
        lambda f: f.refunds, drill="/admin/transactions"),
    Kpi("refunds_count", "Refunds (count)", "count", "down", "Refunds that succeeded in the period.",
        lambda f: f.refunds_count, drill="/admin/transactions"),
    Kpi("voids", "Voided items", "cents", "down", "Value of items voided after they were sent to the kitchen.",
        lambda f: f.voided_items_cents),
    Kpi("voided_orders", "Voided orders", "count", "down", "Whole orders voided in the period.",
        lambda f: f.voided_orders),
    Kpi("food_sales", "Food sales", "cents", "up", "Net sales of products whose sales class is food.",
        lambda f: f.sales_by_class()["food"]),
    Kpi("beverage_sales", "Beverage sales", "cents", "up", "Net sales of non-alcoholic drinks.",
        lambda f: f.sales_by_class()["beverage"]),
    Kpi("alcohol_sales", "Alcohol sales", "cents", "up", "Net sales of alcoholic drinks.",
        lambda f: f.sales_by_class()["alcohol"]),
    Kpi("other_sales", "Other sales", "cents", None, "Net sales of products classed as other.",
        lambda f: f.sales_by_class()["other"]),
    Kpi("discount_percent", "Discounts % of sales", "percent", "down", "(Discounts ÷ gross sales) × 100.",
        lambda f: _pct(f.discounts, f.gross)),
    Kpi("refund_percent", "Refunds % of sales", "percent", "down",
        "(Sales part of refunds ÷ gross sales) × 100.", lambda f: _pct(f.refund_sales, f.gross)),
    Kpi("void_percent", "Voids % of sales", "percent", "down",
        "(Voided items ÷ (gross sales + voided items)) × 100.",
        lambda f: _pct(f.voided_items_cents, f.gross + f.voided_items_cents)),
    Kpi("revenue_per_day", "Net sales per operating day", "cents", "up",
        "Net sales ÷ business days the location was open in the period (so far).",
        lambda f: _div(f.net, f.business_days)),
    Kpi("cogs", "Cost of goods sold (estimate)", "cents", "down",
        "Recipe usage + waste ± stock count and manual corrections, at weighted-average cost.",
        lambda f: f.cogs_cents, permission=P.ANALYTICS_FINANCIAL, completeness=_cogs_data, unfiltered_only=True),
    Kpi("theoretical_cogs", "Recipe cost of items sold", "cents", "down",
        "What the recipes of the items sold cost, before waste and count differences.",
        lambda f: f.usage_cents, permission=P.ANALYTICS_FINANCIAL, unfiltered_only=True),
    Kpi("waste", "Recorded waste", "cents", "down", "Stock recorded as waste, at cost.",
        lambda f: f.waste_cents, permission=P.ANALYTICS_FINANCIAL, unfiltered_only=True, drill="/admin/inventory"),
    Kpi("gross_margin_percent", "Gross margin (estimate)", "percent", "up", "(Gross profit ÷ net sales) × 100.",
        lambda f: _pct(f.net - f.cogs_cents, f.net), permission=P.ANALYTICS_FINANCIAL, completeness=_cogs_data,
        unfiltered_only=True),
    Kpi("labour_cost", "Labour cost", "cents", "down",
        "Hours on the time clock × hourly rate, before payroll taxes and benefits.",
        lambda f: f.labour_cents, permission=P.ANALYTICS_FINANCIAL, completeness=_labour_data,
        unfiltered_only=True, drill="/admin/staff"),
    Kpi("labour_hours", "Labour hours", "hours", None, "Hours on the time clock, minus unpaid breaks.",
        lambda f: round(f.labour_hours, 1), permission=P.ANALYTICS_LABOUR, unfiltered_only=True,
        drill="/admin/staff"),
    Kpi("sales_per_labour_hour", "Sales per labour hour", "cents", "up",
        "Net sales ÷ labour hours (from 15 minutes clocked).",
        lambda f: _div(f.net, f.labour_hours) if f.labour_hours >= 0.25 else None, permission=P.ANALYTICS_LABOUR,
        unfiltered_only=True),
    Kpi("remake_rate", "Remake rate", "percent", "down", "Items made again ÷ items sold × 100.",
        lambda f: round(f.remade_quantity / f.items_sold * 100, 1) if f.items_sold else None, drill="/admin/orders"),
    Kpi("remakes", "Remakes", "count", "down", "Items made again after they were sent (the bill is unchanged).",
        lambda f: f.remakes),
    Kpi("items_sold", "Items sold", "count", "up", "Item quantity on closed orders, voided items left out.",
        lambda f: f.items_sold),
    Kpi("tickets_late", "Late kitchen tickets", "count", "down",
        "Tickets done later than the location's late-after time (Kitchen settings).", lambda f: f.tickets_late,
        drill="/admin/kitchen-performance"),
    Kpi("marketing_spend", "Marketing spend", "cents", None,
        "Monthly marketing spend entered under Analytics settings, prorated to the days in the period.",
        lambda f: round(f.marketing_cents), permission=P.ANALYTICS_FINANCIAL, completeness=_marketing_data,
        unfiltered_only=True),
    Kpi("new_customers", "New customers", "count", "up",
        "Customers whose first paid order (at any location) was in this period. Only orders with a customer "
        "attached count.", lambda f: f.new_customers, unfiltered_only=True, drill="/admin/customers"),
    Kpi("customer_acquisition_cost", "Customer acquisition cost", "cents", "down",
        "Marketing spend ÷ new customers.",
        lambda f: _div(f.marketing_cents, f.new_customers) if f.marketing_cents else None,
        permission=P.ANALYTICS_FINANCIAL, completeness=_marketing_data, unfiltered_only=True),
]}

PRIMARY = ["gross_sales", "net_sales", "transactions", "guests", "average_transaction", "average_per_guest",
           "food_cost_percent", "labour_cost_percent", "prime_cost_percent", "gross_profit",
           "average_ticket_minutes", "order_accuracy"]
SALES = ["gross_sales", "discounts", "refunds", "net_sales", "tax", "tax_refunded", "tips", "delivery_fees",
         "gift_cards_sold", "transactions", "guests", "average_transaction", "average_per_guest", "food_sales",
         "beverage_sales", "alcohol_sales", "other_sales", "refunds_count", "voids", "voided_orders", "revenue_per_day",
         "new_customers"]
FINANCIAL = ["net_sales", "cogs", "theoretical_cogs", "waste", "gross_profit", "gross_margin_percent",
             "food_cost_percent", "labour_cost", "labour_hours", "labour_cost_percent", "prime_cost_percent",
             "sales_per_labour_hour", "discount_percent", "refund_percent", "void_percent", "revenue_per_day",
             "marketing_spend", "customer_acquisition_cost"]


# Amounts and counts that add up over days and locations: their targets are per open business day and scale with
# the period. Every other KPI (rates, averages, times) is compared with its target as it is.
NOT_ADDITIVE = {"average_transaction", "average_per_guest", "revenue_per_day", "sales_per_labour_hour",
                "customer_acquisition_cost"}
ADDITIVE = {k for k, v in KPIS.items() if v.unit in ("cents", "count", "hours") and k not in NOT_ADDITIVE}


def allowed(k: Kpi, perms: frozenset[str]) -> bool:
    return k.permission is None or k.permission in perms


def _trend(value: float | None, previous: float | None) -> tuple[float | None, str | None]:
    if value is None or previous is None:
        return None, None
    if previous == 0:
        return None, "flat" if value == 0 else "up"
    change = round((value - previous) / abs(previous) * 100, 1)
    return change, "flat" if abs(change) < 1 else ("up" if change > 0 else "down")


def card(k: Kpi, cur: Facts, prev: Facts | None) -> dict:
    blocked = k.unfiltered_only and cur.filtered
    value = None if blocked or not k.tracked else k.value(cur)
    previous = None if blocked or not k.tracked or prev is None else k.value(prev)
    change, trend = _trend(value, previous)
    status = None
    if trend and k.better:
        status = "neutral" if trend == "flat" else ("good" if trend == k.better else "bad")
    share, note = (None, None)
    if blocked:
        note = FILTERED_NOTE
    elif not k.tracked:
        note = "Not tracked yet"
    elif k.completeness:
        share, note = k.completeness(cur)
    if isinstance(value, float) and k.unit in ("cents", "count"):
        value = round(value)
    if isinstance(previous, float) and k.unit in ("cents", "count"):
        previous = round(previous)
    return {"key": k.key, "label": k.label, "unit": k.unit, "better": k.better, "value": value,
            "previous": previous, "change_percent": change, "trend": trend, "status": status, "target": None,
            "target_status": None, "available": value is not None, "tracked": k.tracked, "explanation": k.explanation,
            "completeness_percent": share, "note": note, "drill": k.drill}


def cards(keys: list[str], cur: Facts, prev: Facts | None, perms: frozenset[str]) -> list[dict]:
    """KPI values the caller may see; restricted ones are left out entirely, not sent empty."""
    return [card(KPIS[k], cur, prev) for k in keys if allowed(KPIS[k], perms)]
