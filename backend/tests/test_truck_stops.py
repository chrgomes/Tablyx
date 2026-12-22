"""Quick service part 2: truck stops. A food truck sells from one stop at a time; online ordering opens and closes
with its stops and sends pickups to the stop's address, a stop can use an event menu, and reports split sales by
stop (adding up to the period's total)."""
from datetime import UTC, datetime, timedelta

import pytest

from conftest import Tenant, owner_engine
from sqlalchemy import text
from test_online import ALL_DAY, Customer, burger, configure
from test_quick_service import cash, register


def iso(dt: datetime) -> str:
    return dt.isoformat()


def now() -> datetime:
    return datetime.now(UTC)


@pytest.fixture
def truck(client):
    """A food truck with the simple menu, a server (1234) on the POS, and online ordering on (open all week by its
    weekly hours, which stop windows replace)."""
    t = register(client, "food_truck")
    m = t.simple_menu()
    sam = t.employee("Server", "1234", first_name="Sam")
    term = t.terminal()
    term.login("1234")
    shop = {"t": t, "m": m, "term": term}
    sf = configure(shop, hours=ALL_DAY, accept_mode="auto")
    return {**shop, "slug": sf["slug"], "sam": sam}


def stop(t: Tenant, place="Ontario Place", start=None, hours=2, status=201, **extra):
    start = start or now() - timedelta(minutes=10)
    body = {"place_name": place, "address": "955 Lake Shore Blvd W", "starts_at": iso(start),
            "ends_at": iso(start + timedelta(hours=hours)), **extra}
    return t.post(f"/locations/{t.location_id}/stops", body, status)


def test_trucks_sell_from_stops_and_others_do_not(truck, client):
    t, term = truck["t"], truck["term"]
    loc = t.get("/locations")[0]
    assert loc["business_type"] == "food_truck" and loc["truck_stops"]
    assert term.get("/devices/current")["location"]["truck_stops"]
    view = term.get("/pos/stops")
    assert view["enabled"] and view["current"] is None and view["upcoming"] == [] and view["menus"]
    for kind in ("restaurant", "quick_service", "food_cart"):
        other = register(client, kind)
        assert not other.get("/locations")[0]["truck_stops"]
        other.post(f"/locations/{other.location_id}/stops", {
            "place_name": "Park", "starts_at": iso(now()), "ends_at": iso(now() + timedelta(hours=1))}, 400)
    # the setting can be turned off: the truck keeps its weekly hours again
    t.patch(f"/locations/{t.location_id}", {"truck_stops": False})
    assert Customer(truck["slug"]).store()["is_open"]


def test_ordering_is_closed_without_a_stop_and_follows_the_stop(truck):
    t, m = truck["t"], truck["m"]
    cust = Customer(truck["slug"])
    s = cust.store()
    assert s["stops_mode"] and not s["is_open"] and s["current_stop"] is None  # weekly hours say open: ignored
    slots = cust.store("/slots")
    assert slots["asap"] is None and slots["days"] == []
    cust.checkout([burger(m)], status=400)

    here = stop(t, "Ontario Place", notes="By the east gate")
    later = stop(t, "Distillery District", start=now() + timedelta(days=1), hours=3)
    s = cust.store()
    assert s["is_open"] and s["current_stop"]["place_name"] == "Ontario Place"
    assert s["current_stop"]["notes"] == "By the east gate"
    assert s["pickup_address"] == "Ontario Place, 955 Lake Shore Blvd W"
    assert [u["place_name"] for u in s["upcoming_stops"]] == ["Distillery District"]
    # times on offer are inside stops only
    slots = cust.store("/slots")
    assert slots["asap"] is not None
    times = [datetime.fromisoformat(x) for d in slots["days"] for x in d["times"]]
    windows = [(datetime.fromisoformat(x["starts_at"]), datetime.fromisoformat(x["ends_at"])) for x in (here, later)]
    assert times and all(any(a <= x <= b for a, b in windows) for x in times)
    assert any(x >= windows[1][0] for x in times)  # tomorrow's stop can be ordered ahead

    out = cust.checkout([burger(m)])
    assert out["order"]["pickup_address"] == "Ontario Place, 955 Lake Shore Blvd W"
    with owner_engine.connect() as c:
        rows = list(c.execute(text("SELECT truck_stop_id FROM orders WHERE location_id = :l"), {"l": t.location_id}))
    assert [str(r[0]) for r in rows] == [here["id"]]

    # an order for tomorrow is collected at tomorrow's stop
    tomorrow = next(x for x in times if x >= windows[1][0])
    out = cust.checkout([burger(m)], scheduled_for=iso(tomorrow))
    assert out["order"]["pickup_address"].startswith("Distillery District")

    # when the stop ends, ordering closes until the next one
    t.post(f"/stops/{here['id']}/end")
    s = cust.store()
    assert not s["is_open"] and s["current_stop"] is None
    cust.checkout([burger(m)], status=400)


def test_stop_rules(truck, client):
    t = truck["t"]
    a = stop(t, "Harbourfront", start=now() + timedelta(hours=1), hours=3)
    # no overlaps, sensible windows, not in the past, at most a day
    r = stop(t, "Elsewhere", start=now() + timedelta(hours=2), hours=1, status=409)
    assert r["error"]["code"] == "stop_overlap"
    assert stop(t, "Back to back", start=now() + timedelta(hours=4), hours=1)["place_name"] == "Back to back"
    assert stop(t, "Long", start=now() + timedelta(days=2), hours=30, status=400)["error"]["code"] == "stop_too_long"
    assert stop(t, "Past", start=now() - timedelta(hours=3), hours=1, status=400)["error"]["code"] == "stop_in_past"
    assert stop(t, "Far", start=now() + timedelta(days=90), status=400)["error"]["code"] == "stop_too_far"
    t.post(f"/locations/{t.location_id}/stops", {"place_name": "Backwards", "starts_at": iso(now() + timedelta(hours=9)),
                                                 "ends_at": iso(now() + timedelta(hours=8))}, 400)
    # an event menu must be one of this business's active menus
    other = register(client, "food_truck")
    foreign = other.post("/menus", {"restaurant_id": other.restaurant_id, "name": "Theirs", "location_ids": []}, 201)
    r = stop(t, "Fair", start=now() + timedelta(days=3), menu_id=foreign["id"], status=400)
    assert r["error"]["code"] == "invalid_menu"
    # a stop that has not started can move or go; one that has started can only end
    moved = t.patch(f"/stops/{a['id']}", {"starts_at": iso(now() + timedelta(hours=1, minutes=30))})
    assert moved["status"] == "upcoming"
    t.post(f"/stops/{a['id']}/end", status=400)
    running = stop(t, "Now", start=now() - timedelta(minutes=5), hours=1)
    assert running["status"] == "current"
    t.patch(f"/stops/{running['id']}", {"starts_at": iso(now() - timedelta(minutes=30))}, 400)
    assert t.patch(f"/stops/{running['id']}", {"place_name": "Now and here"})["place_name"] == "Now and here"
    r = t.client.delete(f"/api/v1/stops/{running['id']}", headers=t.h)
    assert r.status_code == 400 and r.json()["error"]["code"] == "stop_started"
    assert t.client.delete(f"/api/v1/stops/{a['id']}", headers=t.h).status_code == 204
    ended = t.post(f"/stops/{running['id']}/end")
    assert ended["status"] == "ended"
    t.patch(f"/stops/{running['id']}", {"place_name": "Too late"}, 400)
    listing = t.get(f"/locations/{t.location_id}/stops")
    assert [s_["place_name"] for s_ in listing] == ["Now and here", "Back to back"]
    # staff without location management cannot plan stops; other tenants cannot see them
    truck["term"].post(f"/locations/{t.location_id}/stops", {}, 403)
    other.get(f"/locations/{t.location_id}/stops", status=404)
    actions = {a_["action"] for a_ in t.get("/audit-logs?entity_type=truck_stop")["items"]}
    assert {"stop.created", "stop.updated", "stop.deleted", "stop.ended"} <= actions


def test_pos_starts_and_ends_a_stop_and_orders_are_tagged(truck):
    t, m, term = truck["t"], truck["m"], truck["term"]
    r = term.post("/pos/stops/start", {"place_name": "Ontario Place"}, 400)  # needs an end time
    assert r["error"]["code"] == "validation_error"
    started = term.post("/pos/stops/start", {"place_name": "Ontario Place", "address": "955 Lake Shore Blvd W",
                                             "ends_at": iso(now() + timedelta(hours=3))})
    assert started["status"] == "current"
    view = term.get("/pos/stops")
    assert view["current"]["id"] == started["id"]
    assert term.post("/pos/stops/start", {"place_name": "Elsewhere", "ends_at": iso(now() + timedelta(hours=1))},
                     409)["error"]["code"] == "stop_running"
    order = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, status=201)
    assert order["truck_stop_id"] == started["id"]
    assert term.get("/pos/stops")["current"]["orders"] == 1
    assert Customer(truck["slug"]).store()["is_open"]

    ended = term.post("/pos/stops/end")
    assert ended["status"] == "ended"
    assert term.get("/pos/stops")["current"] is None
    term.post("/pos/stops/end", status=400)
    loose = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, status=201)
    assert loose["truck_stop_id"] is None  # sold between stops
    assert not Customer(truck["slug"]).store()["is_open"]

    # a stop entered ahead starts early when the truck gets there
    planned = stop(t, "Distillery District", start=now() + timedelta(hours=1), hours=2)
    early = term.post("/pos/stops/start", {"stop_id": planned["id"]})
    assert early["id"] == planned["id"] and early["status"] == "current"
    assert early["ends_at"] == planned["ends_at"]


def test_event_menu_replaces_the_menu_during_its_stop(truck):
    t, m, term = truck["t"], truck["m"], truck["term"]
    event = t.post("/menus", {"restaurant_id": t.restaurant_id, "name": "Festival", "location_ids": []}, 201)
    t.post(f"/menus/{event['id']}/categories", {"name": "Drinks", "product_ids": [m["coffee"]["id"]]}, 201)
    cust = Customer(truck["slug"])
    # the next stop's event menu is what online customers see before it starts
    fair = stop(t, "Fair", start=now() + timedelta(minutes=30), hours=2, menu_id=event["id"])
    assert fair["menu_name"] == "Festival"
    online = cust.store("/menu")
    assert [mm["name"] for mm in online["menus"]] == ["Festival"]
    assert {p["name"] for p in online["products"]} == {"Coffee"}
    assert {p["name"] for p in term.get("/pos/menu")["products"]} >= {"Burger", "Coffee"}  # the POS: not yet
    term.post("/pos/stops/start", {"stop_id": fair["id"]})
    assert {p["name"] for p in term.get("/pos/menu")["products"]} == {"Coffee"}
    r = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, status=400)  # not on the event menu
    assert r["error"]["code"] in ("product_unavailable", "not_on_menu", "validation_error"), r
    coffee = {"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][0]["id"]}
    term.post("/orders", {"channel": "takeout", "items": [coffee]}, status=201)
    cust.checkout([burger(m)], status=400)
    assert cust.checkout([coffee])["order"]["pickup_address"].startswith("Fair")
    term.post("/pos/stops/end")
    assert {p["name"] for p in term.get("/pos/menu")["products"]} >= {"Burger", "Coffee"}  # back to normal


def test_reports_split_sales_by_stop_and_add_up(truck):
    t, m, term = truck["t"], truck["m"], truck["term"]

    def sell(n=1):
        o = term.post("/orders", {"channel": "takeout", "items": [burger(m)] * n}, status=201)
        cash(term, o["id"], o["total_cents"])
        return o

    a = term.post("/pos/stops/start", {"place_name": "Ontario Place", "ends_at": iso(now() + timedelta(hours=2))})
    sell(2)
    term.post("/pos/stops/end")
    sell()  # between stops
    b = term.post("/pos/stops/start", {"place_name": "Distillery District",
                                       "ends_at": iso(now() + timedelta(hours=2))})
    sell()
    sell(3)
    day = datetime.now().date()
    q = {"location_id": t.location_id, "period": "custom", "compare": "none",
         "start": (day - timedelta(days=1)).isoformat(), "end": (day + timedelta(days=1)).isoformat()}
    s = t.get("/analytics/sales", params=q)
    rows = {r["place_name"]: r for r in s["by_stop"]}
    assert set(rows) == {"Ontario Place", "Distillery District", "No stop"}
    assert [r["place_name"] for r in s["by_stop"]][-1] == "No stop"
    assert (rows["Ontario Place"]["orders"], rows["Distillery District"]["orders"], rows["No stop"]["orders"]) == (1, 2, 1)
    assert rows["Ontario Place"]["net_cents"] == 2500 and rows["Distillery District"]["net_cents"] == 5000
    assert rows["Distillery District"]["items"] == 4
    assert rows["Distillery District"]["top_items"] == [{"name": "Burger", "quantity": 4}]
    totals = {c["key"]: c["value"] for c in s["totals"]}
    assert sum(r["net_cents"] for r in s["by_stop"]) == totals["net_sales"] == 8750
    assert sum(r["orders"] for r in s["by_stop"]) == totals["transactions"] == 4
    assert sum(r["tips_cents"] for r in s["by_stop"]) == totals["tips"]
    # one stop on its own
    only = t.get("/analytics/sales", params={**q, "stop_id": b["id"]})
    assert {c["key"]: c["value"] for c in only["totals"]}["net_sales"] == 5000
    assert only["filters"]["stop_id"] == b["id"]
    assert a["id"] != b["id"]


def test_restaurant_reports_have_no_stop_breakdown(tenant: Tenant):
    s = tenant.get("/analytics/sales", params={"location_id": tenant.location_id, "period": "last_7_days",
                                               "compare": "none"})
    assert "by_stop" not in s


def test_offline_sales_are_tagged_with_their_stop(truck):
    from test_offline_cash import sale, upload

    t, m, term = truck["t"], truck["m"], truck["term"]
    t.patch(f"/locations/{t.location_id}", {"offline_cash": True})
    dev = term.get("/devices/current")["device"]
    t.patch(f"/devices/{dev['id']}", {"offline_enabled": True})
    here = stop(t, "Ontario Place", start=now() - timedelta(hours=1), hours=3)
    kit = term.post("/pos/offline/kit", {})
    ev = sale(m, kit, kit["number_start"], emp=truck["sam"]["id"], at=now() - timedelta(minutes=20))
    assert upload(term, kit["kit_id"], [ev])["results"][0]["status"] == "saved"
    with owner_engine.connect() as c:
        got = c.execute(text("SELECT truck_stop_id FROM orders WHERE client_order_id = :i"), {"i": ev["id"]}).scalar()
    assert str(got) == here["id"]
