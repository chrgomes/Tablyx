"""Phase 6: inventory and food cost. Recipes (products, variants, modifiers, unit conversion), deduction when items
are sent to the kitchen, restock or waste on voids, counts, adjustments, suppliers, purchase orders and receiving
with weighted-average cost, low-stock alerts, valuation, food cost and location-specific stock."""
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from conftest import Tenant, owner_engine


def cid() -> str:
    return uuid.uuid4().hex


def sql(q: str, **params):
    with owner_engine.begin() as c:
        return c.execute(text(q), params)


def D(v) -> Decimal:  # noqa: N802
    return Decimal(str(v))


@pytest.fixture
def inv(tenant: Tenant):
    t = tenant
    m = t.simple_menu()
    t.employee("Server", "1234", first_name="Sam")
    t.employee("Manager", "9999", first_name="Mia")
    term = t.terminal()
    term.login("1234")
    supplier = t.post("/inventory/suppliers", {"name": "Fresh Foods Ltd", "email": "orders@fresh.example",
                                               "lead_days": 2}, 201)
    beef = t.post("/inventory/items", {"name": "Ground beef", "category": "Meat", "unit": "kg",
                                       "purchase_unit": "case (5 kg)", "units_per_purchase": "5",
                                       "cost_cents": "1200", "default_supplier_id": supplier["id"]}, 201)
    buns = t.post("/inventory/items", {"name": "Brioche bun", "category": "Bakery", "unit": "each",
                                       "cost_cents": "45"}, 201)
    bacon = t.post("/inventory/items", {"name": "Bacon", "category": "Meat", "unit": "g", "cost_cents": "2.5"}, 201)
    beans = t.post("/inventory/items", {"name": "Coffee beans", "category": "Dry goods", "unit": "kg",
                                        "cost_cents": "3000"}, 201)
    loc = t.location_id
    # 150 g patty + 1 bun per burger; bacon add-on 40 g; coffee 18 g small / 24 g large
    t.put(f"/inventory/recipes/products/{m['burger']['id']}", {"lines": [
        {"item_id": beef["id"], "quantity": "150", "unit": "g"},
        {"item_id": buns["id"], "quantity": "1", "unit": "each"}]})
    t.put(f"/inventory/recipes/modifiers/{m['extras']['modifiers'][0]['id']}", {"lines": [
        {"item_id": bacon["id"], "quantity": "40", "unit": "g"}]})
    t.put(f"/inventory/recipes/products/{m['coffee']['id']}", {"lines": [
        {"item_id": beans["id"], "quantity": "18", "unit": "g"},
        {"item_id": beans["id"], "variant_id": m["coffee"]["variants"][1]["id"], "quantity": "24", "unit": "g"}]})
    for item, qty in ((beef, "10"), (buns, "40"), (bacon, "2000"), (beans, "2")):
        t.post("/inventory/counts", {"location_id": loc, "lines": [{"item_id": item["id"], "counted": qty}]}, 201)
    return {"t": t, "m": m, "term": term, "beef": beef, "buns": buns, "bacon": bacon, "beans": beans,
            "supplier": supplier, "loc": loc}


def stock(t: Tenant, loc: str) -> dict:
    return {i["name"]: i for i in t.get(f"/inventory/items?location_id={loc}")}


def burger(m, bacon=False):
    mods = [{"modifier_id": m["doneness"]["modifiers"][0]["id"]}]
    if bacon:
        mods.append({"modifier_id": m["extras"]["modifiers"][0]["id"]})
    return {"product_id": m["burger"]["id"], "modifiers": mods}


def test_units_and_recipe_validation(inv):
    t, m = inv["t"], inv["m"]
    # grams do not convert to "each"
    r = t.put(f"/inventory/recipes/products/{m['burger']['id']}", {"lines": [
        {"item_id": inv["buns"]["id"], "quantity": "1", "unit": "g"}]}, status=400)
    assert r["error"]["code"] == "unit_mismatch"
    # a variant of another product
    t.put(f"/inventory/recipes/products/{m['burger']['id']}", {"lines": [
        {"item_id": inv["beef"]["id"], "variant_id": m["coffee"]["variants"][0]["id"], "quantity": "1",
         "unit": "g"}]}, status=400)
    rec = t.get(f"/inventory/recipes/products/{m['burger']['id']}")
    assert len(rec["lines"]) == 2 and rec["cost_cents"] == 180 + 45  # 0.15 kg × $12 + bun
    # the unit of an item with history cannot change
    body = {k: inv["beef"][k] for k in ("name", "category", "purchase_unit", "units_per_purchase", "cost_cents",
                                        "default_supplier_id")}
    assert t.patch(f"/inventory/items/{inv['beef']['id']}", {**body, "unit": "lb"}, status=409)["error"]["code"] \
        == "unit_locked"


def test_sending_to_the_kitchen_deducts_recipe_quantities(inv):
    t, m, term, loc = inv["t"], inv["m"], inv["term"], inv["loc"]
    order = term.post("/orders", {"channel": "takeout", "items": [
        {**burger(m, bacon=True), "quantity": 2},
        {"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][1]["id"]}]}, 201)
    assert stock(t, loc)["Ground beef"]["on_hand"] == "10.0000"  # nothing until sent
    term.post(f"/orders/{order['id']}/send")
    s = stock(t, loc)
    assert D(s["Ground beef"]["on_hand"]) == D("9.7")  # 2 × 150 g
    assert D(s["Brioche bun"]["on_hand"]) == 38
    assert D(s["Bacon"]["on_hand"]) == 1920  # 2 × 40 g
    assert D(s["Coffee beans"]["on_hand"]) == D("1.976")  # large: 24 g (the variant's line replaces 18 g)
    mv = t.get(f"/inventory/movements?location_id={loc}&kind=sale")
    assert mv["total"] == 4 and all(x["order_number"] == order["order_number"] for x in mv["items"])
    beef = next(x for x in mv["items"] if x["item_name"] == "Ground beef")
    assert D(beef["quantity"]) == D("-0.3") and beef["value_cents"] == -360


def test_void_before_preparation_restocks_after_preparation_is_waste(inv):
    t, m, term, loc = inv["t"], inv["m"], inv["term"], inv["loc"]
    order = term.post("/orders", {"channel": "takeout", "items": [burger(m), burger(m)]}, 201)
    order = term.post(f"/orders/{order['id']}/send")
    first, second = order["items"]
    # not started: back on the shelf
    term.post(f"/orders/{order['id']}/items/{first['id']}/void", {"reason": "Customer changed mind",
                                                                   "approval": {"pin": "9999"}})
    s = stock(t, loc)
    assert D(s["Ground beef"]["on_hand"]) == D("9.85") and D(s["Brioche bun"]["on_hand"]) == 39
    # the kitchen starts the ticket; voiding now records waste
    sql("UPDATE kitchen_tickets SET status = 'preparing' WHERE order_id = :o", o=order["id"])
    term.post(f"/orders/{order['id']}/items/{second['id']}/void", {"reason": "Dropped", "approval": {"pin": "9999"}})
    s = stock(t, loc)
    assert D(s["Ground beef"]["on_hand"]) == D("9.85")  # still used
    waste = t.get(f"/inventory/movements?location_id={loc}&kind=waste")["items"]
    assert {w["item_name"] for w in waste} == {"Ground beef", "Brioche bun"}
    assert all("Dropped" in w["reason"] for w in waste)
    # voiding the order again changes nothing (already reversed)
    term.post(f"/orders/{order['id']}/void", {"reason": "Test", "approval": {"pin": "9999"}})
    assert D(stock(t, loc)["Ground beef"]["on_hand"]) == D("9.85")


def test_order_void_restocks_items_not_started(inv):
    t, m, term, loc = inv["t"], inv["m"], inv["term"], inv["loc"]
    order = term.post("/orders", {"channel": "takeout", "items": [{**burger(m), "quantity": 3}]}, 201)
    term.post(f"/orders/{order['id']}/send")
    assert D(stock(t, loc)["Brioche bun"]["on_hand"]) == 37
    term.post(f"/orders/{order['id']}/void", {"reason": "Wrong table", "approval": {"pin": "9999"}})
    assert D(stock(t, loc)["Brioche bun"]["on_hand"]) == 40


def test_low_stock_alert_count_adjust_and_waste(inv):
    t, m, term, loc = inv["t"], inv["m"], inv["term"], inv["loc"]
    t.put(f"/inventory/items/{inv['buns']['id']}/levels/{loc}", {"reorder_point": "38", "par_level": "60"})
    assert t.get(f"/inventory/items?location_id={loc}&low_only=true") == []
    order = term.post("/orders", {"channel": "takeout", "items": [{**burger(m), "quantity": 2}]}, 201)
    term.post(f"/orders/{order['id']}/send")
    low = t.get(f"/inventory/items?location_id={loc}&low_only=true")
    assert [i["name"] for i in low] == ["Brioche bun"] and low[0]["low"]
    # suggested purchase order: up to par (60 - 38 = 22 buns, purchase unit is 1 each)
    sug = t.get(f"/inventory/purchase-orders/suggest?location_id={loc}")
    assert [(s["item_name"], s["quantity"]) for s in sug] == [("Brioche bun", "22")]
    # waste in another unit, adjustments, a count with variance
    t.post("/inventory/waste", {"location_id": loc, "reason": "Spoiled",
                                "lines": [{"item_id": inv["beef"]["id"], "quantity": "500", "unit": "g"}]}, 201)
    assert D(stock(t, loc)["Ground beef"]["on_hand"]) == D("9.2")
    t.post("/inventory/adjustments", {"location_id": loc, "item_id": inv["beef"]["id"], "quantity": "0",
                                      "reason": "x"}, status=400)
    t.post("/inventory/adjustments", {"location_id": loc, "item_id": inv["beef"]["id"], "quantity": "-0.2",
                                      "reason": "Transfer to catering"}, 201)
    counted = t.post("/inventory/counts", {"location_id": loc, "lines": [
        {"item_id": inv["beef"]["id"], "counted": "8.5"}, {"item_id": inv["buns"]["id"], "counted": "38"}]}, 201)
    assert len(counted) == 1 and D(counted[0]["quantity"]) == D("-0.5") and counted[0]["kind"] == "count"
    assert stock(t, loc)["Ground beef"]["last_counted_at"]
    # a server cannot manage inventory
    term.get(f"/inventory/items?location_id={loc}", status=403)


def test_purchase_order_receiving_updates_stock_and_average_cost(inv):
    t, loc, beef = inv["t"], inv["loc"], inv["beef"]
    po = t.post("/inventory/purchase-orders", {"location_id": loc, "supplier_id": inv["supplier"]["id"], "lines": [
        {"item_id": beef["id"], "quantity": "2", "unit_cost_cents": 7500},  # 2 cases of 5 kg at $75 ($15/kg)
        {"item_id": inv["buns"]["id"], "quantity": "48", "unit_cost_cents": 50}]}, 201)
    assert po["status"] == "draft" and po["total_cents"] == 15000 + 2400 and po["number"] == 1001
    line_beef, line_buns = po["lines"]
    t.post(f"/inventory/purchase-orders/{po['id']}/receive", {"lines": [
        {"line_id": line_beef["id"], "quantity": "1"}]}, status=409)  # not sent yet
    t.post(f"/inventory/purchase-orders/{po['id']}/send")
    po = t.post(f"/inventory/purchase-orders/{po['id']}/receive", {"lines": [
        {"line_id": line_beef["id"], "quantity": "1"}]})
    assert po["status"] == "partial"
    s = stock(t, loc)
    assert D(s["Ground beef"]["on_hand"]) == 15
    # average cost: (10 kg × $12 + 5 kg × $15) / 15 kg = $13/kg
    assert D(s["Ground beef"]["cost_cents"]) == 1300
    po = t.post(f"/inventory/purchase-orders/{po['id']}/receive", {"lines": [
        {"line_id": line_beef["id"], "quantity": "1"}, {"line_id": line_buns["id"], "quantity": "48",
                                                        "unit_cost_cents": 55}]})
    assert po["status"] == "received" and po["received_at"]
    s = stock(t, loc)
    assert D(s["Ground beef"]["on_hand"]) == 20 and D(s["Brioche bun"]["on_hand"]) == 88
    received = t.get(f"/inventory/movements?location_id={loc}&kind=receive")
    assert received["total"] == 3
    t.post(f"/inventory/purchase-orders/{po['id']}/cancel", status=409)
    # valuation: on hand × average cost
    val = t.get(f"/inventory/valuation?location_id={loc}")
    meat = next(r for r in val["by_category"] if r["category"] == "Meat")
    assert meat["value_cents"] == 20 * 1350 + 2000 * 2.5  # beef avg now (15×13 + 5×15)/20 = $13.50
    assert val["total_cents"] == sum(r["value_cents"] for r in val["by_category"])


def test_food_cost_reports(inv):
    t, m, term, loc = inv["t"], inv["m"], inv["term"], inv["loc"]
    costs = {(c["name"], c["variant_name"]): c for c in t.get("/inventory/food-cost/products")}
    b = costs[("Burger", None)]
    assert b["cost_cents"] == 225 and b["food_cost_percent"] == 18.0 and b["has_recipe"]
    assert costs[("Coffee", "Small")]["cost_cents"] == 54 and costs[("Coffee", "Large")]["cost_cents"] == 72
    assert costs[("Lager", None)]["has_recipe"] is False
    order = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, 201)
    order = term.post(f"/orders/{order['id']}/send")
    term.post(f"/orders/{order['id']}/payments", {"client_payment_id": cid(), "method": "cash",
                                                  "amount_cents": order["total_cents"]}, 201)
    now = datetime.now(UTC)
    s = t.get("/inventory/food-cost/summary", params={"location_id": loc, "start": (now - timedelta(hours=1))
                                                      .isoformat(), "end": (now + timedelta(hours=1)).isoformat()})
    assert s["net_sales_cents"] == 1250 and s["usage_cents"] == 225 and s["food_cost_percent"] == 18.0


def test_location_specific_stock(inv):
    t, m, loc = inv["t"], inv["m"], inv["loc"]
    loc2 = t.post("/locations", {"restaurant_id": t.restaurant_id, "name": "Uptown", "province": "ON"}, 201)["id"]
    t.post("/inventory/counts", {"location_id": loc2, "lines": [{"item_id": inv["buns"]["id"], "counted": "5"}]}, 201)
    t.employee("Server", "2345", first_name="Una", location_ids=[loc2])
    term2 = t.terminal(location_id=loc2, name="Uptown till")
    term2.login("2345")
    t.patch(f"/menus/{m['menu']['id']}", {"name": "All day", "location_ids": [loc, loc2]})
    order = term2.post("/orders", {"channel": "takeout", "items": [burger(m)]}, 201)
    term2.post(f"/orders/{order['id']}/send")
    assert D(stock(t, loc2)["Brioche bun"]["on_hand"]) == 4
    assert D(stock(t, loc)["Brioche bun"]["on_hand"]) == 40  # the other location is untouched
    # tenant isolation: another company sees none of it
    other = Tenant(t.client)
    assert other.get(f"/inventory/items?location_id={other.location_id}") == []
    other.delete(f"/inventory/items/{inv['buns']['id']}", status=404)
