"""Truck extras: prices at a stop (festival prices without separate products), ordering ahead with the menu and
prices of the stop chosen, and staff labour split by stop in reports."""
from datetime import datetime, timedelta

import pytest

from test_online import Customer, burger
from test_quick_service import cash, register
from test_truck_stops import iso, now, stop, truck  # noqa: F401


def coffee(m, size=0) -> dict:
    return {"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][size]["id"]}


def lines(o) -> dict:
    return {(i["name"], i["variant_name"]): i["unit_price_cents"] for i in o["items"]}


def test_stop_prices_apply_on_the_pos_and_online_while_the_stop_runs(truck, client):  # noqa: F811
    t, m, term = truck["t"], truck["m"], truck["term"]
    large = m["coffee"]["variants"][1]["id"]
    fair = stop(t, "Fair", prices=[{"product_id": m["burger"]["id"], "price_cents": 1500},
                                   {"product_id": m["coffee"]["id"], "variant_id": large, "price_cents": 400}])
    listed = {(p["product_name"], p["variant_name"]): (p["price_cents"], p["usual_cents"]) for p in fair["prices"]}
    assert listed == {("Burger", None): (1500, 1250), ("Coffee", "Large"): (400, 325)}

    o = term.post("/orders", {"channel": "takeout", "items": [burger(m), coffee(m, 1), coffee(m, 0)]}, status=201)
    assert lines(o) == {("Burger", None): 1500, ("Coffee", "Large"): 400, ("Coffee", "Small"): 250}
    menu = {p["name"]: p for p in term.get("/pos/menu")["products"]}
    assert menu["Burger"]["price_cents"] == 1500
    assert [v["price_cents"] for v in menu["Coffee"]["variants"]] == [250, 400]

    cust = Customer(truck["slug"])
    online = {p["name"]: p for p in cust.store("/menu")["products"]}
    assert online["Burger"]["price_cents"] == 1500
    assert cust.checkout([burger(m)])["order"]["subtotal_cents"] == 1500

    # the prices go with the stop: after it, the usual prices
    t.post(f"/stops/{fair['id']}/end")
    o = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, status=201)
    assert lines(o) == {("Burger", None): 1250}

    # prices can be changed on an upcoming stop, and are checked
    later = stop(t, "Market", start=now() + timedelta(days=1))
    assert later["prices"] == []
    url = f"/stops/{later['id']}"
    t.patch(url, {"prices": [{"product_id": m["burger"]["id"], "price_cents": 1400}]})
    assert [p["price_cents"] for p in t.get(f"/locations/{t.location_id}/stops")[-1]["prices"]] == [1400]
    bad = [
        ([{"product_id": m["burger"]["id"], "price_cents": 1}] * 2, "duplicate_price"),
        ([{"product_id": m["coffee"]["id"], "price_cents": 300}], "variant_required"),  # sizes are priced one by one
        ([{"product_id": m["burger"]["id"], "variant_id": large, "price_cents": 300}], "variant_unavailable"),
    ]
    other = register(client, "restaurant").simple_menu()
    bad.append(([{"product_id": other["burger"]["id"], "price_cents": 1}], "invalid_product"))
    for prices, code in bad:
        assert t.patch(url, {"prices": prices}, 400)["error"]["code"] == code
    t.patch(url, {"prices": [{"product_id": m["burger"]["id"], "price_cents": -1}]}, 422)
    t.patch(url, {"prices": []})
    assert t.get(f"/locations/{t.location_id}/stops")[-1]["prices"] == []


def test_ordering_ahead_uses_the_chosen_stops_menu_prices_and_times(truck):  # noqa: F811
    t, m = truck["t"], truck["m"]
    event = t.post("/menus", {"restaurant_id": t.restaurant_id, "name": "Festival", "location_ids": []}, 201)
    t.post(f"/menus/{event['id']}/categories", {"name": "Drinks", "product_ids": [m["coffee"]["id"]]}, 201)
    park = stop(t, "Park")
    fair = stop(t, "Fair", start=now() + timedelta(days=1), hours=3, menu_id=event["id"],
                prices=[{"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][0]["id"],
                         "price_cents": 300}])
    cust = Customer(truck["slug"])
    assert [u["id"] for u in cust.store()["upcoming_stops"]] == [fair["id"]]
    # today: the usual menu; ordering for the fair: the fair's menu and prices
    assert {p["name"] for p in cust.store("/menu")["products"]} >= {"Burger", "Coffee"}
    ahead = cust.store(f"/menu?stop_id={fair['id']}")
    assert [x["name"] for x in ahead["menus"]] == ["Festival"]
    assert [v["price_cents"] for v in ahead["products"][0]["variants"]] == [300, 325]
    # pickup times for the fair only
    slots = cust.store(f"/slots?stop_id={fair['id']}")
    times = [datetime.fromisoformat(x) for d in slots["days"] for x in d["times"]]
    start, end = datetime.fromisoformat(fair["starts_at"]), datetime.fromisoformat(fair["ends_at"])
    assert times and all(start <= x <= end for x in times) and slots["asap"] is None

    out = cust.checkout([coffee(m)], stop_id=fair["id"], scheduled_for=iso(times[0]))
    assert out["order"]["subtotal_cents"] == 300 and out["order"]["pickup_address"].startswith("Fair")
    r = cust.checkout([burger(m)], stop_id=fair["id"], scheduled_for=iso(times[0]), status=400)
    assert r["error"]["code"] == "product_unavailable"  # not on the fair's menu
    r = cust.checkout([coffee(m)], stop_id=fair["id"], status=400)  # as soon as possible is at the park
    assert r["error"]["code"] in ("time_unavailable", "closed_now")
    # without choosing, the pickup time decides: an order for tomorrow uses the fair's menu and prices
    out = cust.checkout([coffee(m)], scheduled_for=iso(times[1]))
    assert out["order"]["subtotal_cents"] == 300
    assert cust.checkout([burger(m)], scheduled_for=iso(times[1]), status=400)["error"]["code"] == \
        "product_unavailable"
    # and today's order uses today's
    assert cust.checkout([burger(m)])["order"]["subtotal_cents"] == 1250
    # a stop that is over cannot be chosen
    t.post(f"/stops/{park['id']}/end")
    assert cust.store(f"/menu?stop_id={park['id']}", 400)["error"]["code"] == "stop_not_found"


def test_labour_is_split_by_stop(truck):  # noqa: F811
    t, m, term = truck["t"], truck["m"], truck["term"]
    t.patch(f"/employees/{truck['sam']['id']}", {"hourly_rate_cents": 3000})
    t0 = now().replace(second=0, microsecond=0)  # stop times are kept to the minute
    here = stop(t, "Ontario Place", start=t0 - timedelta(minutes=60), hours=2)
    o = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, status=201)
    cash(term, o["id"], o["total_cents"])
    # a 100-minute shift: 60 minutes driving and setting up, then 40 minutes at the stop
    t.post("/staff/time-entries", {"employee_id": truck["sam"]["id"], "location_id": t.location_id,
                                   "clock_in_at": (t0 - timedelta(minutes=120)).isoformat(),
                                   "clock_out_at": (t0 - timedelta(minutes=20)).isoformat()}, 201)
    day = datetime.now().date()
    q = {"location_id": t.location_id, "period": "custom", "compare": "none",
         "start": (day - timedelta(days=1)).isoformat(), "end": (day + timedelta(days=1)).isoformat()}
    rows = {r["place_name"]: r for r in t.get("/analytics/sales", params=q)["by_stop"]}
    at, off = rows["Ontario Place"], rows["No stop"]
    assert (at["labour_hours"], off["labour_hours"]) == (pytest.approx(2 / 3, abs=0.01), pytest.approx(1.0, abs=0.01))
    assert (at["labour_cents"], off["labour_cents"]) == (2000, 3000)  # by the clock time the shift overlapped
    assert at["labour_percent"] == round(100 * at["labour_cents"] / 1250, 1)
    assert off["orders"] == 0 and off["labour_percent"] is None
    fin = {c["key"]: c["value"] for c in t.get("/analytics/financial", params=q)["totals"]}
    assert fin["labour_cost"] == 5000
    # a report filtered to one stop has no labour split (hours are kept per location)
    only = t.get("/analytics/sales", params={**q, "stop_id": here["id"]})["by_stop"]
    assert all(r["labour_cents"] is None for r in only)
