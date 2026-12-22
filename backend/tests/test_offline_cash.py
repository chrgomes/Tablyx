"""Quick service part 3: cash-only offline mode on one tablet per location. The tablet downloads a kit while online,
sells cash orders without internet, and uploads them later; every upload is safe to repeat."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from sqlalchemy import text

from conftest import API, owner_engine
from test_quick_service import register


def _cart(client):
    """A food cart: offline mode on, a cashier (1234), the first tablet (which becomes the offline tablet)."""
    t = register(client, "food_cart")
    m = t.simple_menu()
    t.employee("Cashier", "1234", first_name="Sam")
    term = t.terminal()
    term.login("1234")
    return t, m, term


@pytest.fixture
def cart(client):
    t, m, term = _cart(client)
    kit = term.post("/pos/offline/kit", {})
    return {"t": t, "m": m, "term": term, "kit": kit}


def burger_line(m, kit, qty=1):
    medium = m["doneness"]["modifiers"][0]
    return {"product_id": m["burger"]["id"], "tax_category_id": m["burger"]["tax_category_id"], "name": "Burger",
            "unit_price_cents": 1250, "quantity": qty, "line_total_cents": 1250 * qty,
            "modifiers": [{"modifier_id": medium["id"], "group_name": "Doneness", "name": "Medium",
                           "price_delta_cents": 0}]}


def hst(kit):
    return next(r for r in kit["tax_rates"] if r["name"] == "HST")


def cash_round(c):
    r = c % 5
    return c - r if r <= 2 else c + 5 - r


def sale(m, kit, number, *, qty=1, emp=None, at=None, drawer=None, tendered=None, **over):
    """An offline order as the tablet sends it (HST 13% on food, cash rounded to 5 cents)."""
    sub = 1250 * qty
    tax = (sub * 13 + 50) // 100
    total = sub + tax
    due = cash_round(total)
    tendered = tendered or due + 500
    at = at or datetime.now(UTC) - timedelta(minutes=30)
    ev = {"type": "order", "id": uuid.uuid4().hex, "order_number": number, "employee_id": emp,
          "opened_at": (at - timedelta(minutes=2)).isoformat(), "closed_at": at.isoformat(), "dine_option": "to_go",
          "customer_name": "Lee", "items": [burger_line(m, kit, qty)], "subtotal_cents": sub, "tax_cents": tax,
          "total_cents": total,
          "taxes": [{"tax_rate_id": hst(kit)["id"], "name": "HST", "rate_percent": "13", "taxable_cents": sub,
                     "amount_cents": tax}],
          "payment": {"client_payment_id": uuid.uuid4().hex, "amount_cents": total, "rounding_cents": due - total,
                      "tendered_cents": tendered, "change_cents": tendered - due}}
    if drawer:
        ev["drawer_client_id"] = drawer
    ev.update(over)
    return ev


def upload(term, kit_id, events, status=200):
    """Sync uses only the tablet's own cookie: no PIN session needed."""
    r = term.client.post(f"{API}/pos/offline/sync", json={"kit_id": kit_id, "events": events})
    assert r.status_code == status, r.text
    return r.json()


def test_cart_gets_offline_mode_and_its_first_tablet_becomes_the_offline_tablet(cart):
    t, term, kit = cart["t"], cart["term"], cart["kit"]
    assert t.get(f"/locations/{t.location_id}")["offline_cash"] is True
    dev = term.get("/devices/current")
    assert dev["device"]["offline_enabled"] is True and dev["location"]["offline_cash"] is True
    # the kit: 72 hours, a block of 300 order numbers, the menu, tax rates, who may sell, the drawer
    issued = datetime.fromisoformat(kit["issued_at"])
    assert datetime.fromisoformat(kit["valid_until"]) - issued == timedelta(hours=72)
    assert kit["number_end"] - kit["number_start"] == 299
    assert {p["name"] for p in kit["menu"]["products"]} >= {"Burger", "Coffee"}
    assert hst(kit)["rate_percent"] == "13.0000" and hst(kit)["category_ids"]
    assert [s["name"] for s in kit["staff"] if s["role"] == "Cashier"] == ["Sam"]
    assert "pin" not in str(kit["staff"]).lower()  # PINs never leave the server
    assert kit["drawer"]["open"] is None and kit["receipt"]["business"]["name"] == "Dogs on Queen"
    assert kit["kitchen"]["routes"].get(cart["m"]["burger"]["id"])  # burgers go to the kitchen
    # online orders keep counting after the block
    order = term.post("/orders", {"channel": "takeout", "items": [
        {"product_id": cart["m"]["burger"]["id"],
         "modifiers": [{"modifier_id": cart["m"]["doneness"]["modifiers"][0]["id"]}]}]}, status=201)
    assert order["order_number"] > kit["number_end"]


def test_offline_mode_is_off_elsewhere_and_needs_counter_service(client):
    t = register(client, "quick_service")
    t.employee("Cashier", "1234")
    term = t.terminal()
    term.login("1234")
    assert term.get("/devices/current")["device"]["offline_enabled"] is False
    assert term.post("/pos/offline/kit", {}, status=400)["error"]["code"] == "offline_off"
    loc = t.patch(f"/locations/{t.location_id}", {"offline_cash": True})
    assert loc["offline_cash"] is True
    # turned on later: the tablet is chosen in Devices
    assert term.post("/pos/offline/kit", {}, status=400)["error"]["code"] == "offline_not_this_device"
    dev_id = term.get("/devices/current")["device"]["id"]
    t.patch(f"/devices/{dev_id}", {"offline_enabled": True})
    assert term.post("/pos/offline/kit", {})["kit_id"]
    # a restaurant (no counter service) cannot keep offline mode
    loc = t.patch(f"/locations/{t.location_id}", {"business_type": "restaurant", "apply_defaults": True})
    assert loc["offline_cash"] is False
    loc = t.patch(f"/locations/{t.location_id}", {"offline_cash": True})
    assert loc["offline_cash"] is False


def test_one_offline_tablet_per_location(cart):
    t, term = cart["t"], cart["term"]
    second = t.terminal(name="Till 2")
    second.login("1234")
    assert second.get("/devices/current")["device"]["offline_enabled"] is False
    assert second.post("/pos/offline/kit", {}, status=400)["error"]["code"] == "offline_not_this_device"
    t.patch(f"/devices/{second.get('/devices/current')['device']['id']}", {"offline_enabled": True})
    assert term.get("/devices/current")["device"]["offline_enabled"] is False
    assert second.post("/pos/offline/kit", {})["kit_id"]
    # the first tablet's kit no longer counts for new kits, but what it already sold still uploads
    assert term.post("/pos/offline/kit", {}, status=400)["error"]["code"] == "offline_not_this_device"
    kit, m = cart["kit"], cart["m"]
    out = upload(term, kit["kit_id"], [sale(m, kit, kit["number_start"], emp=_sam(t))])
    assert out["saved"] == 1


def _sam(t):
    return next(e["id"] for e in t.get("/employees") if e["first_name"] == "Sam")


def test_a_day_offline_uploads_once_even_when_retried(cart):
    t, m, term, kit = cart["t"], cart["m"], cart["term"], cart["kit"]
    sam, n = _sam(t), kit["number_start"]
    start = datetime.now(UTC) - timedelta(hours=3)
    drawer = uuid.uuid4().hex
    o1 = sale(m, kit, n, emp=sam, at=start + timedelta(minutes=5), drawer=drawer)
    o2 = sale(m, kit, n + 1, qty=2, emp=sam, at=start + timedelta(minutes=9), drawer=drawer, tendered=5000)
    cash_in = o1["payment"]["amount_cents"] + o1["payment"]["rounding_cents"] + o2["payment"]["amount_cents"] \
        + o2["payment"]["rounding_cents"]
    events = [
        {"type": "drawer_open", "id": drawer, "employee_id": sam, "opened_at": start.isoformat(),
         "opening_float_cents": 10000},
        o1, o2,
        {"type": "drawer_close", "id": uuid.uuid4().hex, "drawer_client_id": drawer, "employee_id": sam,
         "closed_at": (start + timedelta(hours=2)).isoformat(), "counted_cents": 10000 + cash_in - 5},
    ]
    # the upload is cut off after the first two events...
    first = upload(term, kit["kit_id"], events[:2])
    assert [r["status"] for r in first["results"]] == ["saved", "saved"]
    # ...and the tablet sends everything again
    out = upload(term, kit["kit_id"], events)
    assert [r["status"] for r in out["results"]] == ["duplicate", "duplicate", "saved", "saved"]
    assert (out["saved"], out["duplicates"], out["rejected"]) == (2, 2, 0)
    again = upload(term, kit["kit_id"], events)
    assert again["duplicates"] == 4 and again["saved"] == 0

    # each order is there once, closed and paid in cash, at the time it was sold
    orders = t.get("/orders", params={"location_id": t.location_id, "status": "closed"})["items"]
    mine = sorted((o for o in orders if o["order_number"] in (n, n + 1)), key=lambda o: o["order_number"])
    assert [o["order_number"] for o in mine] == [n, n + 1]
    full = t.get(f"/orders/{mine[1]['id']}")
    assert full["payment_status"] == "paid" and full["total_cents"] == 2825 and full["dine_option"] == "to_go"
    assert full["closed_at"].startswith((start + timedelta(minutes=9)).isoformat()[:16])
    assert all(i["status"] == "sent" for i in full["items"]) and full["sync_note"] is None
    receipt = t.get(f"/orders/{mine[0]['id']}/receipt")
    assert receipt["payments"][0]["method"] == "cash" and receipt["payments"][0]["rounding_cents"] == 2
    # the drawer: opened and closed offline, with both cash sales and a 5-cent short count
    drawers = t.get("/cash-drawers", params={"location_id": t.location_id})
    d = next(x for x in drawers if x["status"] == "closed")
    assert d["expected_cents"] == 10000 + cash_in and d["over_short_cents"] == -5
    # the upload log
    st = t.get(f"/locations/{t.location_id}/offline")
    assert st["device_name"] == "Till 1" and st["offline_orders_7d"] == 2
    assert [(s["saved"], s["duplicates"]) for s in st["recent_syncs"]] == [(0, 4), (2, 2), (2, 0)]
    logs = t.get("/audit-logs", params={"action": "order.synced_offline"})
    assert len([x for x in logs["items"] if x["action"] == "order.synced_offline"]) == 2


def test_sale_is_kept_as_sold_with_notes_when_things_changed(cart):
    t, m, term, kit = cart["t"], cart["m"], cart["term"], cart["kit"]
    sam = _sam(t)
    # the burger went up while the tablet was offline
    t.patch(f"/products/{m['burger']['id']}", {"base_price_cents": 1350})
    a = sale(m, kit, kit["number_start"], emp=sam)
    # a number outside the tablet's block is replaced with a fresh one
    outside = kit["number_end"] + 50
    b = sale(m, kit, outside, emp=sam)
    # totals that do not match the server's calculation are kept as the tablet charged them
    c = sale(m, kit, kit["number_start"] + 2, emp=sam, tax_cents=150, total_cents=1400)
    c["payment"].update(amount_cents=1400, rounding_cents=0, tendered_cents=1400, change_cents=0)
    # and so is a number already taken (here by the first sale)
    d = sale(m, kit, kit["number_start"], emp=sam)
    out = upload(term, kit["kit_id"], [a, b, c, d])
    ra, rb, rc, rd = out["results"]
    assert out["saved"] == 4
    assert "prices changed" in ra["note"]
    assert rb["order_number"] > kit["number_end"] and f"renumbered from #{outside}" in rb["note"]
    assert rd["order_number"] > kit["number_end"] and f"renumbered from #{kit['number_start']}" in rd["note"]
    assert "totals differ" in rc["note"]
    order = t.get(f"/orders/{rc['order_id']}")
    assert order["total_cents"] == 1400 and order["payment_status"] == "paid"
    assert t.get(f"/orders/{ra['order_id']}")["items"][0]["unit_price_cents"] == 1250
    # the owner's offline tablet screen lists the four sales with their notes, newest upload first
    flagged = t.get(f"/locations/{t.location_id}/offline")["flagged_orders"]
    assert sorted(f["id"] for f in flagged) == sorted(r["order_id"] for r in (ra, rb, rc, rd))
    assert any("renumbered" in f["sync_note"] for f in flagged) and all(f["sync_note"] for f in flagged)


def test_sync_belongs_to_the_tablet(cart, client):
    t, m, kit = cart["t"], cart["m"], cart["kit"]
    other = t.terminal(name="Till 2")
    ev = sale(m, kit, kit["number_start"], emp=_sam(t))
    assert upload(other, kit["kit_id"], [ev], status=409)["error"]["code"] == "offline_kit_unknown"
    r = client.post(f"{API}/pos/offline/sync", json={"kit_id": kit["kit_id"], "events": [ev]})
    assert r.status_code == 401  # no tablet cookie
    # a different restaurant cannot reuse an order id that is already taken
    t2, m2, term2 = _cart(client)
    kit2 = term2.post("/pos/offline/kit", {})
    upload(cart["term"], kit["kit_id"], [ev])
    clash = sale(m2, kit2, kit2["number_start"], emp=_sam(t2), id=ev["id"])
    res = upload(term2, kit2["kit_id"], [clash])["results"][0]
    assert res["status"] == "saved"  # ids are per restaurant: another restaurant's order is never matched
    assert t2.get(f"/orders/{res['order_id']}")["order_number"] == kit2["number_start"]


def test_refreshed_kit_keeps_its_number_block_while_there_is_room(cart):
    term, kit = cart["term"], cart["kit"]
    again = term.post("/pos/offline/kit", {"kit_id": kit["kit_id"], "next_number": kit["number_start"] + 10})
    assert (again["number_start"], again["number_end"]) == (kit["number_start"] + 10, kit["number_end"])
    near_end = term.post("/pos/offline/kit", {"kit_id": again["kit_id"], "next_number": kit["number_end"] - 20})
    assert near_end["number_start"] > kit["number_end"]
    assert near_end["number_end"] - near_end["number_start"] == 299
    # the replaced kit can still upload what it sold
    out = upload(term, kit["kit_id"], [sale(cart["m"], kit, kit["number_start"] + 3, emp=_sam(cart["t"]))])
    assert out["saved"] == 1 and out["results"][0]["order_number"] == kit["number_start"] + 3


def test_drawer_opened_online_takes_offline_cash(cart):
    t, m, term, kit = cart["t"], cart["m"], cart["term"], cart["kit"]
    drawer = term.post("/pos/drawer/open", {"opening_float_cents": 15000}, status=201)
    kit = term.post("/pos/offline/kit", {})
    assert kit["drawer"]["open"]["id"] == drawer["id"] and kit["drawer"]["open"]["expected_cents"] == 15000
    ev = sale(m, kit, kit["number_start"], emp=_sam(t), drawer_session_id=drawer["id"])
    upload(term, kit["kit_id"], [ev])
    close = {"type": "drawer_close", "id": uuid.uuid4().hex, "drawer_session_id": drawer["id"],
             "employee_id": _sam(t), "closed_at": datetime.now(UTC).isoformat(), "counted_cents": 0,
             "count_detail": {"10000": 1, "5000": 1, "1000": 1, "500": 1}}
    res = upload(term, kit["kit_id"], [close])["results"][0]
    assert res["status"] == "saved"
    d = next(x for x in t.get("/cash-drawers", params={"location_id": t.location_id}) if x["id"] == drawer["id"])
    assert d["status"] == "closed" and d["expected_cents"] == 15000 + 1415 and d["counted_cents"] == 16500


def test_offline_sales_reach_stock_and_reports(cart):
    t, m, term, kit = cart["t"], cart["m"], cart["term"], cart["kit"]
    buns = t.post("/inventory/items", {"name": "Bun", "category": "Bakery", "unit": "each", "cost_cents": "45"}, 201)
    t.put(f"/inventory/recipes/products/{m['burger']['id']}", {"lines": [
        {"item_id": buns["id"], "quantity": "1", "unit": "each"}]})
    t.post("/inventory/counts", {"location_id": t.location_id, "lines": [{"item_id": buns["id"], "counted": "40"}]},
           201)
    sold_at = datetime.now(UTC) - timedelta(days=2)
    ev = sale(m, kit, kit["number_start"], qty=3, emp=_sam(t), at=sold_at)
    upload(term, kit["kit_id"], [ev])
    upload(term, kit["kit_id"], [ev])  # a retry takes nothing more out of stock
    stock = {i["name"]: i for i in t.get(f"/inventory/items?location_id={t.location_id}")}
    assert float(stock["Bun"]["on_hand"]) == 37
    # the sale counts on the day it was made
    day = sold_at.astimezone().date()
    s = t.get("/analytics/sales", params={"location_id": t.location_id, "period": "custom", "compare": "none",
                                          "start": (day - timedelta(days=1)).isoformat(),
                                          "end": (day + timedelta(days=1)).isoformat()})
    totals = {c["key"]: c for c in s["totals"]}
    assert totals["net_sales"]["value"] == 3750


def test_sale_after_the_72_hour_limit_is_kept_and_flagged(cart):
    t, m, term, kit = cart["t"], cart["m"], cart["term"], cart["kit"]
    # a clock running fast cannot date a sale in the future
    ahead = sale(m, kit, kit["number_start"], emp=_sam(t), at=datetime.now(UTC) + timedelta(days=1))
    res = upload(term, kit["kit_id"], [ahead])["results"][0]
    assert res["status"] == "saved" and res["note"] is None
    assert datetime.fromisoformat(t.get(f"/orders/{res['order_id']}")["closed_at"]) <= datetime.now(UTC)
    # the kit ran out (as if 72 hours had passed): a sale after that is still saved, with a note for the owner
    with owner_engine.begin() as c:
        c.execute(text("UPDATE offline_kits SET valid_until = now() - interval '2 hours' WHERE id = :k"),
                  {"k": kit["kit_id"]})
    late = sale(m, kit, kit["number_start"] + 1, emp=_sam(t), at=datetime.now(UTC) - timedelta(minutes=5))
    res = upload(term, kit["kit_id"], [late])["results"][0]
    assert res["status"] == "saved" and "after the 72-hour offline limit" in res["note"]
