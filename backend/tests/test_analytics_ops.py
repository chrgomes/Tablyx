"""Phase 7b: void reason codes and order accuracy, remakes (waste, a rush ticket, the bill unchanged), the kitchen,
menu engineering, inventory, front-of-house and labour reports, a server's own shift, older reports on business
days, and employee start and end dates."""
import os
import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import API, Tenant, owner_engine
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

TZ = ZoneInfo("America/Toronto")


def cid() -> str:
    return uuid.uuid4().hex


def pay_cash(term, o, tip=0):
    return term.post(f"/orders/{o['id']}/payments", {"client_payment_id": cid(), "method": "cash",
                                                     "amount_cents": o["total_cents"], "tip_cents": tip}, 201)


def report(t: Tenant, path: str, status=200, **params):
    return t.get(f"/analytics/{path}", status, params={"location_id": t.location_id, "period": "today",
                                                      "compare": "none", **params})


def cards(d) -> dict:
    return {c["key"]: c for c in d["totals"]}


def summary(d) -> dict:
    return {x["key"]: x for x in d["summary"]}


def rows(d, key) -> list[dict]:
    return next(t for t in d["tables"] if t["key"] == key)["rows"]


@pytest.fixture
def shop(tenant: Tenant):
    t = tenant
    m = t.simple_menu()
    sam = t.employee("Server", "1234", first_name="Sam")
    mia = t.employee("Manager", "9999", first_name="Mia")
    term = t.terminal()
    term.login("1234")
    beef = t.post("/inventory/items", {"name": "Ground beef", "category": "Meat", "unit": "kg",
                                       "cost_cents": "1200"}, 201)
    buns = t.post("/inventory/items", {"name": "Brioche bun", "category": "Bakery", "unit": "each",
                                       "cost_cents": "45"}, 201)
    beans = t.post("/inventory/items", {"name": "Coffee beans", "category": "Dry goods", "unit": "kg",
                                        "cost_cents": "3000"}, 201)
    keg = t.post("/inventory/items", {"name": "Lager keg", "category": "Beer", "unit": "l", "cost_cents": "400"},
                 201)
    t.put(f"/inventory/recipes/products/{m['burger']['id']}", {"lines": [
        {"item_id": beef["id"], "quantity": "150", "unit": "g"},
        {"item_id": buns["id"], "quantity": "1", "unit": "each"}]})
    t.put(f"/inventory/recipes/products/{m['coffee']['id']}", {"lines": [
        {"item_id": beans["id"], "quantity": "18", "unit": "g"}]})
    t.put(f"/inventory/recipes/products/{m['beer']['id']}", {"lines": [
        {"item_id": keg["id"], "quantity": "0.5", "unit": "l"}]})
    for item, qty in ((beef, "10"), (buns, "40"), (beans, "2"), (keg, "50")):
        t.post("/inventory/counts", {"location_id": t.location_id, "lines": [{"item_id": item["id"],
                                                                              "counted": qty}]}, 201)
    return {"t": t, "m": m, "term": term, "sam": sam, "mia": mia, "beef": beef}


def burger(m, **kw) -> dict:
    return {"product_id": m["burger"]["id"], "modifiers": [{"modifier_id": m["doneness"]["modifiers"][0]["id"]}],
            **kw}


def order(term, items, **kw) -> dict:
    o = term.post("/orders", {"channel": "takeout", "items": items, **kw}, 201)
    return term.post(f"/orders/{o['id']}/send")


# ---------- void codes, remakes and order accuracy ----------
def test_void_codes_remakes_and_order_accuracy(shop):
    t, term, m = shop["t"], shop["term"], shop["m"]
    beer = {"product_id": m["beer"]["id"]}
    small = m["coffee"]["variants"][0]["id"]
    o1 = order(term, [burger(m)])
    pay_cash(term, o1)
    o2 = order(term, [beer, beer])  # wrong item entered: counts against accuracy
    o2 = term.post(f"/orders/{o2['id']}/items/{o2['items'][0]['id']}/void",
                   {"reason": "rang in twice", "code": "wrong_item_entered", "approval": {"pin": "9999"}})
    assert o2["items"][0]["void_code"] == "wrong_item_entered"
    pay_cash(term, o2)
    o3 = order(term, [{"product_id": m["coffee"]["id"], "variant_id": small}, beer])  # changed mind: not an error
    o3 = term.post(f"/orders/{o3['id']}/items/{o3['items'][0]['id']}/void",
                   {"reason": "changed order", "code": "customer_changed_mind", "approval": {"pin": "9999"}})
    pay_cash(term, o3)
    o4 = order(term, [burger(m), beer])  # a sent void with no code: lowers completeness
    o4 = term.post(f"/orders/{o4['id']}/items/{o4['items'][1]['id']}/void",
                   {"reason": "spilled", "approval": {"pin": "9999"}})
    pay_cash(term, o4)
    term.post(f"/orders/{o4['id']}/items/{o4['items'][0]['id']}/void", {"reason": "x", "code": "nope"}, 422)

    # remake o1's burger after it was paid: the bill stays, a rush ticket fires, the extra portion is waste
    item = t.get(f"/orders/{o1['id']}")["items"][0]
    before = t.get(f"/orders/{o1['id']}")
    url = f"/orders/{o1['id']}/items/{item['id']}/remake"
    term.post(url, {"code": "made_incorrectly"}, 403)  # a server needs a manager's approval
    term.post(url, {"code": "customer_changed_mind", "approval": {"pin": "9999"}}, 400)  # not a remake reason
    after = term.post(url, {"code": "made_incorrectly", "note": "under-cooked", "approval": {"pin": "9999"}})
    assert after["total_cents"] == before["total_cents"] and after["status"] == "closed"
    with owner_engine.begin() as c:
        n, rush = c.execute(text("SELECT count(*), bool_or(priority) FROM kitchen_tickets kt "
                                 "WHERE kt.order_id = :o"), {"o": o1["id"]}).one()
        waste = c.execute(text("SELECT sum(quantity), min(reason) FROM stock_movements WHERE kind = 'waste' "
                               "AND item_id = :i"), {"i": shop["beef"]["id"]}).one()
        sales = c.execute(text("SELECT count(*) FROM stock_movements WHERE kind = 'sale' AND item_id = :i"),
                          {"i": shop["beef"]["id"]}).scalar()
    assert n == 2 and rush
    assert float(waste[0]) == pytest.approx(-0.15) and waste[1].startswith("Remake: Burger")
    assert sales == 2  # o1 and o4: the remake is not a sale
    logs = t.get("/audit-logs", params={"action": "order.item_remade"})["items"]
    assert logs and logs[0]["data"]["code"] == "made_incorrectly"
    # an item not sent yet cannot be remade
    o5 = term.post("/orders", {"channel": "takeout", "items": [beer]}, 201)
    term.post(f"/orders/{o5['id']}/items/{o5['items'][0]['id']}/remake", {"code": "quality",
                                                                          "approval": {"pin": "9999"}}, 409)

    d = report(t, "kitchen")
    c = cards(d)
    # 4 closed orders; o1 (remake) and o2 (wrong item) had errors
    assert c["order_accuracy"]["value"] == 50.0
    assert c["order_accuracy"]["note"] and "1 voided item" in c["order_accuracy"]["note"]
    assert c["order_accuracy"]["completeness_percent"] == pytest.approx(66.7, abs=0.1)
    assert c["remakes"]["value"] == 1
    assert c["remake_rate"]["value"] == 25.0  # 1 remade ÷ 4 items sold
    reasons = {(r["kind"], r["reason"]): r for r in rows(d, "reasons")}
    assert reasons[("Remake", "Made incorrectly")]["count"] == 1
    assert reasons[("Void", "Wrong item entered")]["error"] == "Yes"
    assert reasons[("Void", "Customer changed their mind")]["error"] == "No"
    assert reasons[("Void", "No reason code")]["count"] == 1
    assert rows(d, "remakes")[0]["item"] == "Burger"

    inv = report(t, "inventory")
    assert cards(inv)["waste"]["value"] == 225  # the whole recipe again: 150 g at $12/kg and a $0.45 bun
    assert {r["reason"] for r in rows(inv, "waste")} == {"Remake"}

    # item_remakes is append-only for the app role, and tenant-scoped
    with create_engine(os.environ["POS_DATABASE_URL"]).connect() as c:
        assert c.execute(text("SELECT count(*) FROM item_remakes")).scalar() == 0  # no tenant context
        c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": t.me["tenant_id"]})
        assert c.execute(text("SELECT count(*) FROM item_remakes")).scalar() == 1
        with pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text("UPDATE item_remakes SET note = 'x'"))


# ---------- kitchen times ----------
def test_kitchen_times_by_station_and_item(shop):
    t, term, m = shop["t"], shop["term"], shop["m"]
    o1 = order(term, [burger(m), {"product_id": m["beer"]["id"]}])
    o2 = order(term, [burger(m, quantity=2)])
    now = datetime.now(UTC) - timedelta(minutes=1)
    with owner_engine.begin() as c:
        ids = [r[0] for r in c.execute(text("SELECT id FROM kitchen_tickets WHERE order_id IN (:a, :b) "
                                            "ORDER BY order_id = :a DESC"), {"a": o1["id"], "b": o2["id"]})]
        assert len(ids) == 2
        for tid, mins in zip(ids, (8, 20), strict=True):  # o1 took 8 minutes, o2 20 (late after 12)
            c.execute(text("UPDATE kitchen_tickets SET status = 'done', fired_at = :f, done_at = :d WHERE id = :i"),
                      {"f": now - timedelta(minutes=mins), "d": now, "i": tid})
    d = report(t, "kitchen", period="last_7_days")  # any time of day
    st = rows(d, "stations")
    assert len(st) == 1 and st[0]["station"] == "Kitchen"
    assert st[0]["tickets"] == 2 and st[0]["average_minutes"] == 14.0 and st[0]["late"] == 1
    assert st[0]["p90_minutes"] == 20.0
    items = {r["item"]: r for r in rows(d, "items")}
    assert items["Burger"]["quantity"] == 3 and items["Burger"]["average_minutes"] == 14.0
    assert cards(d)["tickets_late"]["value"] == 1
    assert sum(h["tickets"] for h in rows(d, "hours")) == 2
    # exports render the same tables
    r = t.client.get(f"{API}/analytics/export", headers=t.h, params={
        "location_id": t.location_id, "period": "today", "compare": "none", "report": "kitchen", "format": "csv"})
    assert r.status_code == 200 and "By station" in r.content.decode("utf-8-sig")


# ---------- menu engineering ----------
def test_menu_engineering_quadrants(shop):
    t, term, m = shop["t"], shop["term"], shop["m"]
    small = m["coffee"]["variants"][0]["id"]
    o = order(term, [burger(m), {"product_id": m["coffee"]["id"], "variant_id": small, "quantity": 4},
                     {"product_id": m["beer"]["id"]}])
    pay_cash(term, o)
    d = report(t, "menu")
    eng = {r["item"]: r for r in rows(d, "engineering")}
    # Burger: alone in Mains → popular, at the average margin → Star; cost 150 g × $12/kg + $0.45 bun
    assert eng["Burger"]["quadrant"] == "Star" and eng["Burger"]["cost_cents"] == 225
    # Drinks: coffee is 80% of the mix (margin $1.96) and beer 20% (margin $6.00); the average margin is $2.77
    assert eng["Coffee"]["cost_cents"] == 4 * 54 and eng["Coffee"]["mix_percent"] == 80.0
    assert eng["Coffee"]["quadrant"] == "Plowhorse"
    assert eng["Lager"]["cost_cents"] == 200 and eng["Lager"]["quadrant"] == "Puzzle"
    s = summary(d)
    assert s["recipe_coverage"]["value"] == 100.0 and rows(d, "no_recipe") == []
    assert s["star"]["value"] == 1 and s["plowhorse"]["value"] == 1 and s["puzzle"]["value"] == 1
    # a product without a recipe is left out and listed
    t.put(f"/inventory/recipes/products/{m['beer']['id']}", {"lines": []})
    pay_cash(term, order(term, [{"product_id": m["beer"]["id"]}]))
    d = report(t, "menu")
    assert "Lager" not in {r["item"] for r in rows(d, "engineering")}
    assert rows(d, "no_recipe")[0]["item"] == "Lager" and rows(d, "no_recipe")[0]["quantity"] == 2
    assert summary(d)["recipe_coverage"]["note"] == "1 item sold without a recipe is left out"
    # the server sees none of it
    term.get("/analytics/menu", 403, params={"location_id": t.location_id})
    term.get("/analytics/inventory", 403, params={"location_id": t.location_id})


# ---------- front of house ----------
def test_front_of_house_turns_and_course_timing(shop):
    t, term, m = shop["t"], shop["term"], shop["m"]
    area = t.post(f"/locations/{t.location_id}/floor-areas", {"name": "Patio"}, 201)
    t1 = t.post(f"/locations/{t.location_id}/tables", {"label": "T1", "seats": 4, "area_id": area["id"]}, 201)
    t.post(f"/locations/{t.location_id}/tables", {"label": "T2", "seats": 2}, 201)
    o = term.post("/orders", {"channel": "dine_in", "table_id": t1["id"], "guest_count": 3, "items": [
        {"product_id": m["beer"]["id"], "course": 1}, burger(m, course=2)]}, 201)
    o = term.post(f"/orders/{o['id']}/send")
    pay_cash(term, o)
    o2 = term.post("/orders", {"channel": "dine_in", "items": [{"product_id": m["beer"]["id"]}]}, 201)  # no table
    pay_cash(term, term.post(f"/orders/{o2['id']}/send"))
    # seated 60 minutes; first order after 10; the second course 30 minutes after the first
    with owner_engine.begin() as c:
        c.execute(text("UPDATE orders SET opened_at = closed_at - interval '60 minutes' WHERE id IN (:a, :b)"),
                  {"a": o["id"], "b": o2["id"]})
        c.execute(text("UPDATE order_items i SET sent_at = o.opened_at + (CASE WHEN i.course = 2 "
                       "THEN interval '40 minutes' ELSE interval '10 minutes' END) FROM orders o "
                       "WHERE o.id = i.order_id AND o.id IN (:a, :b)"), {"a": o["id"], "b": o2["id"]})
    d = report(t, "front-of-house")
    s = summary(d)
    assert s["dine_in_orders"]["value"] == 2 and s["covers"]["value"] == 3
    assert "1 of 2 dine-in orders have no guest count" in s["covers"]["note"]
    assert s["seated_minutes"]["value"] == 60.0 and s["first_order_minutes"]["value"] == 10.0
    assert s["course_gap_minutes"]["value"] == 30.0
    assert s["net_per_cover"]["value"] == round((800 + 1250) / 3)
    assert s["guest_share"]["value"] == 50.0 and s["revpash"]["value"] is not None
    tables = {r["table"]: r for r in rows(d, "tables")}
    assert tables["T1"]["orders"] == 1 and tables["T1"]["area"] == "Patio" and tables["T1"]["covers"] == 3
    assert tables["T2"]["orders"] == 0


# ---------- labour ----------
def test_labour_scheduled_vs_actual_and_turnover(shop):
    t, sam, mia = shop["t"], shop["sam"], shop["mia"]
    now = datetime.now(UTC).replace(microsecond=0)
    loc = t.location_id
    for emp, start, end in ((sam, 6, 2), (mia, 30, 28)):  # hours ago
        t.post("/staff/shifts", {"employee_id": emp["id"], "location_id": loc, "published": True,
                                 "starts_at": (now - timedelta(hours=start)).isoformat(),
                                 "ends_at": (now - timedelta(hours=end)).isoformat()}, 201)
    # Sam clocks in 10 minutes late and works 3h50; Mia misses her shift; Hal works without a shift
    t.post("/staff/time-entries", {"employee_id": sam["id"], "location_id": loc,
                                   "clock_in_at": (now - timedelta(hours=5, minutes=50)).isoformat(),
                                   "clock_out_at": (now - timedelta(hours=2)).isoformat()}, 201)
    hal = t.employee("Server", "5555", first_name="Hal", hourly_rate_cents=1600)
    t.post("/staff/time-entries", {"employee_id": hal["id"], "location_id": loc,
                                   "clock_in_at": (now - timedelta(hours=2)).isoformat(),
                                   "clock_out_at": (now - timedelta(hours=1)).isoformat()}, 201)
    d = report(t, "labour", period="last_7_days")
    emp = {r["employee"]: r for r in rows(d, "employees")}
    assert emp["Sam"]["scheduled_hours"] == 4.0 and emp["Sam"]["actual_hours"] == pytest.approx(3.83, abs=0.01)
    assert emp["Sam"]["late_starts"] == 1 and emp["Sam"]["labour_cost_cents"] is None  # no hourly rate
    assert emp["Mia"]["missed_shifts"] == 1 and emp["Mia"]["actual_hours"] == 0
    assert emp["Hal"]["unscheduled_shifts"] == 1 and emp["Hal"]["labour_cost_cents"] == 1600
    s = summary(d)
    assert s["scheduled"]["value"] == 6.0 and s["late_starts"]["value"] == 1 and s["missed_shifts"]["value"] == 1

    # start and end dates: turnover
    for e in (sam, mia, hal):
        t.patch(f"/employees/{e['id']}", {"hired_on": "2026-01-05"})
    t.patch(f"/employees/{hal['id']}", {"hired_on": "2026-01-05", "ended_on": "2026-01-04"}, 400)
    gone = t.patch(f"/employees/{hal['id']}", {"is_active": False})
    assert gone["ended_on"] is not None
    d = report(t, "labour", period="last_7_days")
    turnover = summary(d)["turnover"]
    assert turnover["value"] > 0, turnover["note"]
    assert turnover["note"].startswith("1 left")
    back = t.patch(f"/employees/{hal['id']}", {"is_active": True})
    assert back["ended_on"] is None
    # labour needs analytics.labour; the server is refused
    shop["term"].get("/analytics/labour", 403, params={"location_id": loc})


# ---------- a server's own shift ----------
def test_my_shift_shows_only_my_figures(shop):
    t, term, m = shop["t"], shop["term"], shop["m"]
    pay_cash(term, order(term, [burger(m), {"product_id": m["beer"]["id"]}], guest_count=2), tip=300)
    term.post("/orders", {"channel": "takeout", "items": [{"product_id": m["beer"]["id"]}]}, 201)  # still open
    other = t.terminal()
    other.login("9999")
    pay_cash(other, order(other, [{"product_id": m["beer"]["id"]}]))  # Mia's sale is not Sam's
    term.post("/pos/clock/in")
    me = term.get("/analytics/my-shift")
    assert me["checks"] == 1 and me["net_sales_cents"] == 2050 and me["tips_cents"] == 300
    assert me["guests"] == 2 and me["items_sold"] == 2 and me["average_check_cents"] == 2050
    assert me["open_checks"] == 1 and me["on_clock"] is True
    assert {x["name"] for x in me["top_items"]} == {"Burger", "Lager"}
    assert other.get("/analytics/my-shift")["checks"] == 1
    t.get("/analytics/my-shift", 403)  # not from the back office
    term.get("/analytics/kitchen", 403, params={"location_id": t.location_id})


# ---------- older reports on business days ----------
def test_older_reports_count_sales_on_the_business_day(shop):
    t, term, m = shop["t"], shop["term"], shop["m"]
    o = order(term, [burger(m)])
    pay_cash(term, o)
    # closed at 12:15 AM on Saturday 28 November: Friday's business
    when = datetime(2026, 11, 28, 0, 15, tzinfo=TZ)
    with owner_engine.begin() as c:
        c.execute(text("UPDATE orders SET opened_at = :w - interval '1 hour', closed_at = :w WHERE id = :i"),
                  {"w": when, "i": o["id"]})
        c.execute(text("UPDATE stock_movements SET created_at = :w WHERE kind = 'sale'"), {"w": when})
    fri, sat = date(2026, 11, 27), date(2026, 11, 28)
    perf = t.get("/staff/performance", params={"location_id": t.location_id, "start": str(fri),
                                               "end": str(sat)})
    sam = next(r for r in perf if r["name"] == "Sam")
    assert sam["orders"] == 1 and sam["net_sales_cents"] == 1250
    perf = t.get("/staff/performance", params={"location_id": t.location_id, "start": str(sat),
                                               "end": str(sat + timedelta(days=1))})
    assert all(r["orders"] == 0 for r in perf)
    fc = t.get("/inventory/food-cost/summary", params={"location_id": t.location_id, "start_day": str(fri),
                                                       "end_day": str(fri)})
    assert fc["net_sales_cents"] == 1250 and fc["usage_cents"] == 225
    assert t.get("/inventory/food-cost/summary", params={"location_id": t.location_id, "start_day": str(sat),
                                                         "end_day": str(sat)})["net_sales_cents"] == 0
    t.get("/inventory/food-cost/summary", 400, params={"location_id": t.location_id})
