"""Phase 7a: business days, reporting periods, the KPI engine (formulas checked against real orders), the Today
dashboard, exports that match the screen, and who may see what."""
import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from conftest import API, Tenant, new_client, ok, owner_engine
from openpyxl import load_workbook
from sqlalchemy import text

from app.models.tenancy import DEFAULT_BUSINESS_HOURS
from app.modules.analytics.business_day import (
    Hours,
    comparison,
    period,
    validate_business_hours,
)

TZ = ZoneInfo("America/Toronto")


def cid() -> str:
    return uuid.uuid4().hex


def hours(h=None) -> Hours:
    return Hours.of(SimpleNamespace(business_hours=h or DEFAULT_BUSINESS_HOURS, timezone="America/Toronto"))


def local(y, mo, d, hh, mm) -> datetime:
    return datetime(y, mo, d, hh, mm, tzinfo=TZ)


# ---------- business days ----------
def test_business_day_follows_the_opening_not_midnight():
    h = hours()
    fri, sat = date(2026, 12, 18), date(2026, 12, 19)
    assert h.day_of(local(2026, 12, 18, 11, 30)) == fri
    assert h.day_of(local(2026, 12, 18, 23, 59)) == fri
    assert h.day_of(local(2026, 12, 19, 0, 15)) == fri  # 12:15 AM Saturday is still Friday's business
    assert h.day_of(local(2026, 12, 19, 11, 29)) == fri
    assert h.day_of(local(2026, 12, 19, 11, 30)) == sat
    start, end = h.bounds(fri, fri)
    assert (start, end) == (datetime(2026, 12, 18, 16, 30, tzinfo=UTC), datetime(2026, 12, 19, 16, 30, tzinfo=UTC))
    assert h.window(fri)[1] == local(2026, 12, 19, 0, 0)  # Friday closes at midnight
    assert h.window(date(2026, 12, 17))[1] == local(2026, 12, 17, 22, 0)  # Thursday at 10 PM


def test_closed_days_and_late_closes():
    # closed Monday; Sunday runs until 2 AM Monday
    h = hours({**DEFAULT_BUSINESS_HOURS, "0": None, "6": ["17:00", "02:00"]})
    mon = date(2026, 12, 21)
    assert not h.is_open_day(mon)
    assert h.day_start(mon) == local(2026, 12, 22 - 1, 2, 0)  # after Sunday's late close, not midnight
    assert h.day_of(local(2026, 12, 21, 1, 30)) == date(2026, 12, 20)  # 1:30 AM Monday belongs to Sunday
    assert h.day_of(local(2026, 12, 21, 9, 0)) == mon
    assert h.day_of(local(2026, 12, 22, 11, 0)) == mon  # before Tuesday's opening


def test_business_day_across_daylight_saving_change():
    h = hours()  # clocks go back on Sunday 1 Nov 2026
    assert h.day_start(date(2026, 10, 31)) == datetime(2026, 10, 31, 15, 30, tzinfo=UTC)  # EDT
    assert h.day_start(date(2026, 11, 1)) == datetime(2026, 11, 1, 16, 30, tzinfo=UTC)  # EST
    start, end = h.bounds(date(2026, 10, 31), date(2026, 10, 31))
    assert end - start == timedelta(hours=25)


def test_business_hours_validation():
    assert validate_business_hours({"0": ["9:00", "17:00"]})["1"] is None
    for bad in ({"0": ["10:00", "10:00"]}, {"0": ["25:00", "02:00"]}, {"0": ["24:00", "02:00"]}, {"0": ["9"]},
                {"0": ["ab", "10:00"]}, ["x"]):
        with pytest.raises(ValueError):
            validate_business_hours(bad)


# ---------- periods ----------
def test_periods_and_comparisons():
    today = date(2026, 12, 18)  # a Friday
    p = period("last_7_days", today)
    assert (p.start, p.end) == (date(2026, 12, 12), today)
    prev = comparison(p, "last_7_days", "previous")
    assert (prev.start, prev.end) == (date(2026, 12, 5), date(2026, 12, 11))
    ly = comparison(p, "last_7_days", "last_year")
    assert (ly.start, ly.end) == (date(2025, 12, 13), date(2025, 12, 19)) and ly.start.weekday() == p.start.weekday()
    wk = period("this_week", today)
    assert wk.start == date(2026, 12, 14) and comparison(wk, "this_week", "previous").start == date(2026, 12, 7)
    lm = period("last_month", today)
    assert (lm.start, lm.end) == (date(2026, 11, 1), date(2026, 11, 30))
    plm = comparison(lm, "last_month", "previous")
    assert (plm.start, plm.end) == (date(2026, 10, 1), date(2026, 10, 31))  # whole month stays whole
    feb = comparison(period("last_month", date(2027, 3, 5)), "last_month", "last_year")
    assert feb.end == date(2026, 2, 28)
    q = period("this_quarter", today)
    assert q.start == date(2026, 10, 1) and comparison(q, "this_quarter", "previous").start == date(2026, 7, 1)
    assert comparison(p, "last_7_days", "none") is None
    with pytest.raises(ValueError):
        period("custom", today, date(2026, 1, 1), date(2027, 6, 1))
    with pytest.raises(ValueError):
        period("custom", today, today, today - timedelta(days=1))


# ---------- the KPI engine against real orders ----------
@pytest.fixture
def shop(tenant: Tenant):
    t = tenant
    m = t.simple_menu()
    t.patch(f"/categories/{m['drinks']['id']}", {"sales_class": "beverage"})
    assert t.patch(f"/products/{m['beer']['id']}", {"sales_class": "alcohol"})["sales_class"] == "alcohol"
    sam = t.employee("Server", "1234", first_name="Sam")
    mia = t.employee("Manager", "9999", first_name="Mia")
    term = t.terminal()
    term.login("1234")
    return {"t": t, "m": m, "term": term, "sam": sam, "mia": mia}


def pay_cash(term, o, tip=0):
    return term.post(f"/orders/{o['id']}/payments", {"client_payment_id": cid(), "method": "cash",
                                                     "amount_cents": o["total_cents"], "tip_cents": tip}, 201)


def sell(s) -> dict:
    """Three closed orders, one voided item, one voided order and a refund, all today."""
    term, m = s["term"], s["m"]
    # 1. takeout: burger + beer, 10% discount, $2 tip
    o1 = term.post("/orders", {"channel": "takeout", "items": [
        {"product_id": m["burger"]["id"], "modifiers": [{"modifier_id": m["doneness"]["modifiers"][0]["id"]}]},
        {"product_id": m["beer"]["id"]}]}, 201)
    o1 = term.post(f"/orders/{o1['id']}/discount", {"type": "percent", "value": "10", "reason": "regular",
                                                    "approval": {"pin": "9999"}})
    o1 = term.post(f"/orders/{o1['id']}/send")
    p1 = pay_cash(term, o1, tip=200)
    # 2. dine-in with a guest count: two small coffees; later $1.00 refunded
    small = m["coffee"]["variants"][0]["id"]
    o2 = term.post("/orders", {"channel": "dine_in", "guest_count": 2,
                               "items": [{"product_id": m["coffee"]["id"], "variant_id": small, "quantity": 2}]}, 201)
    o2 = term.post(f"/orders/{o2['id']}/send")
    p2 = pay_cash(term, o2)
    term.post(f"/payments/{p2['payment']['id']}/refunds", {"client_refund_id": cid(), "amount_cents": 100,
                                                           "reason": "Cold", "approval": {"pin": "9999"}}, 201)
    # 3. takeout: two beers sent, one voided, the other paid
    o3 = term.post("/orders", {"channel": "takeout", "items": [{"product_id": m["beer"]["id"]},
                                                               {"product_id": m["beer"]["id"]}]}, 201)
    o3 = term.post(f"/orders/{o3['id']}/send")
    o3 = term.post(f"/orders/{o3['id']}/items/{o3['items'][0]['id']}/void",
                   {"reason": "spilled", "approval": {"pin": "9999"}})
    pay_cash(term, o3)
    # 4. a whole order voided (never paid)
    o4 = term.post("/orders", {"channel": "takeout", "items": [{"product_id": m["burger"]["id"], "modifiers": [
        {"modifier_id": m["doneness"]["modifiers"][0]["id"]}]}]}, 201)
    term.post(f"/orders/{o4['id']}/void", {"reason": "walked out", "approval": {"pin": "9999"}})
    orders = [s["t"].get(f"/orders/{o['id']}") for o in (o1, o2, o3)]
    assert all(o["status"] == "closed" for o in orders)
    return {"orders": orders, "p1": p1}


def report(t: Tenant, path="/analytics/dashboard", **params):
    return t.get(path, params={"location_id": t.location_id, "period": "today", "compare": "none", **params})


def cards(data, key="cards") -> dict:
    return {c["key"]: c for c in data[key]}


def test_formulas_match_the_orders(shop):
    t = shop["t"]
    sold = sell(shop)
    o1, o2, o3 = sold["orders"]
    gross = sum(o["subtotal_cents"] for o in sold["orders"])
    discounts = o1["discount_cents"]
    refund_sales = int(Decimal(100) * (o2["subtotal_cents"] - o2["discount_cents"]) / (o2["total_cents"] + 0))
    net = gross - discounts - refund_sales
    assert gross == (1250 + 800) + 500 + 800 and discounts == 205

    d = report(t)
    c = cards(d)
    assert c["gross_sales"]["value"] == gross
    assert c["net_sales"]["value"] == net
    assert c["transactions"]["value"] == 3
    assert c["guests"]["value"] == 2 and "2 of 3 orders have no guest count" in c["guests"]["note"]
    assert c["average_transaction"]["value"] == round(net / 3)
    assert c["average_per_guest"]["value"] == 250  # 500 / 2: orders without a count are left out
    # 7b: tracked; the spilled beer was voided without a reason code, so it is not counted as an error but noted
    assert c["order_accuracy"]["tracked"] is True and c["order_accuracy"]["value"] == 100.0
    assert c["order_accuracy"]["note"] == "1 voided item has no reason code"
    # no time-clock hours: labour and prime cost are unknown, not 0%
    assert c["labour_cost_percent"]["value"] is None and c["prime_cost_percent"]["value"] is None
    assert c["labour_cost_percent"]["note"] == "No time-clock hours in this period"
    assert c["net_sales"]["previous"] is None and d["comparison"] is None

    ch = {x["channel"]: x for x in d["channels"]}
    assert ch["takeout"]["orders"] == 2 and ch["takeout"]["net_cents"] == o1["subtotal_cents"] - discounts + 800
    assert ch["dine_in"]["net_cents"] == 500 - refund_sales
    assert sum(x["net_cents"] for x in d["channels"]) == net
    classes = {x["sales_class"]: x["net_cents"] for x in d["sales_classes"]}
    # item level: the discount spreads over o1's lines in proportion; refunds are not attributed to items
    assert classes["alcohol"] == 1600 - round(205 * 800 / 2050)
    assert classes["beverage"] == 500 and classes["food"] == 1250 - round(205 * 1250 / 2050)
    assert sum(classes.values()) == gross - discounts
    cats = {x["name"]: x for x in d["categories"]}
    assert cats["Drinks"]["quantity"] == 4 and cats["Mains"]["quantity"] == 1  # the voided beer is not counted
    pay = {x["method"]: x for x in d["payments"]}
    assert pay["cash"]["count"] == 3
    assert sum(x["net_cents"] for x in d["daily"]) == net and len(d["daily"]) == 1

    s = report(t, "/analytics/sales")
    tot = cards(s, "totals")
    assert tot["net_sales"]["value"] == net and tot["discounts"]["value"] == discounts
    assert tot["tips"]["value"] == 200
    assert tot["tax"]["value"] == sum(o["tax_cents"] for o in sold["orders"])
    assert tot["refunds"]["value"] == 100 and tot["refunds_count"]["value"] == 1
    assert tot["voids"]["value"] == 800 and tot["voided_orders"]["value"] == 1
    assert tot["alcohol_sales"]["value"] == classes["alcohol"]
    emp = {e["name"]: e for e in s["employees"]}
    assert emp["Sam"]["orders"] == 3 and emp["Sam"]["net_cents"] == net
    items = {p["name"]: p for p in s["products"]}
    assert items["Lager"]["quantity"] == 2 and items["Lager"]["sales_class"] == "alcohol"
    assert items["Coffee"]["sales_class"] == "beverage"  # follows its category

    # a channel filter narrows sales and blocks cost KPIs
    f = cards(report(t, channel="dine_in"))
    assert f["net_sales"]["value"] == 500 - refund_sales and f["transactions"]["value"] == 1
    assert f["labour_cost_percent"]["value"] is None and "filter" in f["labour_cost_percent"]["note"]


def test_business_day_placement_and_comparison(shop):
    t = shop["t"]
    sold = sell(shop)
    o1, o2, o3 = sold["orders"]
    tz = ZoneInfo("America/Toronto")
    # move order 1 to 12:15 AM on a Saturday a few weeks back: it belongs to the Friday before
    sat = date(2026, 11, 28)
    when = datetime(sat.year, sat.month, sat.day, 0, 15, tzinfo=tz)
    # and order 3 to 11:45 AM on that Saturday
    with owner_engine.begin() as c:
        c.execute(text("UPDATE orders SET closed_at = :w WHERE id = :id"), {"w": when, "id": o1["id"]})
        c.execute(text("UPDATE orders SET closed_at = :w WHERE id = :id"),
                  {"w": when.replace(hour=11, minute=45), "id": o3["id"]})
    d = report(t, period="custom", start="2026-11-27", end="2026-11-28")
    daily = {r["day"]: r for r in d["daily"]}
    assert daily["2026-11-27"]["orders"] == 1 and daily["2026-11-27"]["net_cents"] == o1["subtotal_cents"] - 205
    assert daily["2026-11-28"]["orders"] == 1 and daily["2026-11-28"]["net_cents"] == 800
    assert d["period"]["partial"] is False

    # compare with a custom week that holds order 1 only
    d = report(t, period="custom", start="2026-11-28", end="2026-11-28", compare="custom",
               compare_start="2026-11-27", compare_end="2026-11-27")
    c = cards(d)
    assert c["net_sales"]["value"] == 800 and c["net_sales"]["previous"] == o1["subtotal_cents"] - 205
    assert c["net_sales"]["trend"] == "down" and c["net_sales"]["status"] == "bad"
    assert c["net_sales"]["change_percent"] == round((800 - 1845) / 1845 * 100, 1)
    assert d["daily"][0]["compare_net_cents"] == 1845

    t.get("/analytics/dashboard", 400, params={"location_id": t.location_id, "period": "custom", "start": "2027-06-01",
                                               "end": "2027-06-02"})


def test_labour_cost_and_missing_rate(shop):
    t = shop["t"]
    sell(shop)
    now = datetime.now(UTC)
    t.patch(f"/employees/{shop['mia']['id']}", {"hourly_rate_cents": 2000})
    for emp in (shop["sam"], shop["mia"]):
        t.post("/staff/time-entries", {"employee_id": emp["id"], "location_id": t.location_id,
                                       "clock_in_at": (now - timedelta(minutes=90)).isoformat(),
                                       "clock_out_at": (now - timedelta(minutes=30)).isoformat()}, 201)
    d = report(t, "/analytics/financial", period="last_7_days")  # the shifts may straddle today's opening time
    c = cards(d, "totals")
    assert c["labour_hours"]["value"] == pytest.approx(2.0, abs=0.01)
    assert c["labour_cost"]["value"] == 2000
    assert "No hourly rate for Sam" in (c["labour_cost"]["note"] or "")
    deps = {x["department"]: x for x in d["labour_by_department"]}
    assert deps["management"]["cost_cents"] == 2000 and deps["front_of_house"]["hours"] == 1.0
    assert d["notes"]
    # pay rates are visible and editable only with analytics.labour
    assert t.get(f"/employees/{shop['mia']['id']}")["hourly_rate_cents"] == 2000
    role = t.post("/roles", {"name": "HR", "permissions": ["pos.access", "employees.manage"]}, 201)
    t.post("/employees", {"first_name": "Hal", "role_id": role["id"], "pin": "6666",
                          "location_ids": [t.location_id]}, 201)
    temp = t.post("/roles", {"name": "Temp", "permissions": ["pos.access"]}, 201)
    tom = t.post("/employees", {"first_name": "Tom", "role_id": temp["id"], "pin": "7777", "hourly_rate_cents": 1700,
                                "location_ids": [t.location_id]}, 201)
    hal = staff_client(t, "6666")
    assert hal.get(f"/employees/{tom['id']}")["hourly_rate_cents"] is None
    hal.patch(f"/employees/{tom['id']}", {"hourly_rate_cents": 1800}, 403)
    hal.patch(f"/employees/{tom['id']}", {"last_name": "T"})
    logs = t.get("/audit-logs", params={"action": "employee.updated"})["items"]
    mia_log = next(x for x in logs if x["entity_id"] == shop["mia"]["id"])
    assert "2000" not in str(mia_log["data"]) and mia_log["data"]["hourly_rate"] == "changed"


def test_exports_match_the_report(shop):
    t = shop["t"]
    sell(shop)
    s = report(t, "/analytics/sales")
    net = cards(s, "totals")["net_sales"]["value"]
    params = {"location_id": t.location_id, "period": "today", "compare": "none", "report": "sales"}
    r = t.client.get(f"{API}/analytics/export", params={**params, "format": "csv"}, headers=t.h)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    net_row = next(row for row in rows if row and row[0] == "Net sales")
    assert Decimal(net_row[1]) == Decimal(net) / 100
    r = t.client.get(f"{API}/analytics/export", params={**params, "format": "xlsx"}, headers=t.h)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb["Key figures"]
    vals = {row[0]: row[1] for row in ws.iter_rows(values_only=True) if row and row[0]}
    assert Decimal(str(vals["Net sales"])) == Decimal(net) / 100
    r = t.client.get(f"{API}/analytics/export", params={**params, "format": "pdf"}, headers=t.h)
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    logs = t.get("/audit-logs", params={"action": "analytics.exported"})["items"]
    assert len(logs) == 3


def test_today_dashboard(shop):
    t = shop["t"]
    sold = sell(shop)
    open_o = shop["term"].post("/orders", {"channel": "takeout", "items": [{"product_id": shop["m"]["beer"]["id"]}]},
                               201)
    shop["term"].post("/pos/clock/in")
    d = t.get("/analytics/today", params={"location_id": t.location_id})
    c = cards(d)
    o2 = sold["orders"][1]
    net = sum(o["subtotal_cents"] for o in sold["orders"]) - 205 - 100 * 500 // o2["total_cents"]
    assert c["net_sales"]["value"] == net and c["transactions"]["value"] == 3
    assert "food_cost_percent" not in c  # not a Today card
    assert d["open_checks"]["count"] == 1 and d["open_checks"]["total_cents"] == open_o["total_cents"]
    assert d["staff"]["on_clock"] == 1
    kinds = {a["kind"] for a in d["attention"]}
    assert {"voids", "refunds"} <= kinds
    assert len(d["hourly"]) == 24
    assert date.fromisoformat(d["compare_day"]) == date.fromisoformat(d["business_day"]) - timedelta(days=7)
    assert len(d["top_products"]) <= 5


# ---------- access ----------
def staff_client(t: Tenant, pin: str):
    term = t.terminal()
    term.login(pin)
    return term


def test_server_has_no_analytics_and_kpis_respect_permissions(shop):
    t, term = shop["t"], shop["term"]
    q = {"location_id": t.location_id, "period": "today"}
    for path in ("/analytics/dashboard", "/analytics/sales", "/analytics/today", "/analytics/kpis"):
        term.get(path, 403, params=q)
    # a role with view but not financial: cost cards are left out, financial is refused
    role = t.post("/roles", {"name": "Lead", "permissions": ["pos.access", "analytics.view"]}, 201)
    t.post("/employees", {"first_name": "Lee", "role_id": role["id"], "pin": "5555",
                          "location_ids": [t.location_id]}, 201)
    lee = staff_client(t, "5555")
    keys = {c["key"] for c in lee.get("/analytics/dashboard", params=q)["cards"]}
    assert "net_sales" in keys and not keys & {"food_cost_percent", "labour_cost_percent", "prime_cost_percent",
                                               "gross_profit"}
    lee.get("/analytics/financial", 403, params=q)
    lee.get("/analytics/export", 403, params={**q, "format": "csv"})
    assert "employees" not in lee.get("/analytics/sales", params=q)  # no labour permission
    lee.get("/analytics/sales", 403, params={**q, "employee_id": shop["sam"]["id"]})
    assert lee.get("/analytics/dashboard", 400, params={"period": "today"})["error"]["code"] == "location_required"
    kpis = {k["key"] for k in lee.get("/analytics/kpis")}
    assert "gross_profit" not in kpis and "net_sales" in kpis


def test_manager_only_sees_assigned_locations(shop):
    t = shop["t"]
    other = t.post("/locations", {"restaurant_id": t.restaurant_id, "name": "Uptown", "province": "ON",
                                  "city": "Toronto"}, 201)
    mia = staff_client(t, "9999")
    mia.get("/analytics/dashboard", params={"location_id": t.location_id, "period": "today"})
    mia.get("/analytics/dashboard", 403, params={"location_id": other["id"], "period": "today"})
    mia.get("/analytics/today", 403, params={"location_id": other["id"]})
    # the owner sees both, combined
    d = t.get("/analytics/dashboard", params={"period": "today"})
    assert {x["name"] for x in d["locations"]} == {"Downtown", "Uptown"} and "by_location" in d


def test_other_tenants_data_never_leaks(shop):
    sell(shop)
    other = Tenant(new_client())
    d = other.get("/analytics/dashboard", params={"location_id": other.location_id, "period": "today"})
    assert cards(d)["net_sales"]["value"] == 0 and cards(d)["transactions"]["value"] == 0
    other.get("/analytics/dashboard", 404, params={"location_id": shop["t"].location_id, "period": "today"})


# ---------- settings that feed analytics ----------
def test_location_business_hours_and_role_templates(tenant: Tenant):
    t = tenant
    loc = t.get(f"/locations/{t.location_id}")
    assert loc["business_hours"]["4"] == ["11:30", "24:00"] and loc["business_hours"]["0"] == ["11:30", "22:00"]
    hrs = {**loc["business_hours"], "0": None}
    assert t.patch(f"/locations/{t.location_id}", {"business_hours": hrs})["business_hours"]["0"] is None
    err = t.patch(f"/locations/{t.location_id}", {"business_hours": {"0": ["10:00", "10:00"]}}, 422)
    assert "same time" in str(err)
    templates = {x["name"]: x for x in t.get("/roles/templates")}
    assert set(templates) == {"General manager", "Assistant manager", "Kitchen manager", "Multi-location admin"}
    assert "analytics.financial" not in templates["Kitchen manager"]["permissions"]
    assert templates["Multi-location admin"]["all_locations"] is True
    roles = {r["name"]: r for r in t.get("/roles")}
    assert roles["Manager"]["department"] == "management" and roles["Server"]["department"] == "front_of_house"
    r = t.post("/roles", {"name": "Line cook", "permissions": ["pos.access"], "department": "back_of_house"}, 201)
    assert r["department"] == "back_of_house"
    ok(new_client().get(f"{API}/roles/templates"), 401)
