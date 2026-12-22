"""Quick service part 1: business types at sign-up, the counter flow (send to the kitchen after payment, here or to
go, optional name) and the Solo plan."""
import uuid

import pytest

from conftest import API, Tenant, ok


def register(client, business_type: str | None) -> Tenant:
    """A tenant signed up as the given business type (None: the field left out, as older clients do)."""
    t = Tenant.__new__(Tenant)
    t.client = client
    t.email = f"owner-{uuid.uuid4().hex[:8]}@example.com"
    t.password = "correct-horse-battery"
    body = {"company_name": "Street Eats Inc.", "restaurant_name": "Dogs on Queen", "owner_first_name": "Olive",
            "email": t.email, "password": t.password, "location_name": "Queen St cart", "province": "ON"}
    if business_type:
        body["business_type"] = business_type
    tok = ok(client.post(f"{API}/auth/register", json=body), 201)
    t.h = {"Authorization": f"Bearer {tok['access_token']}"}
    t.me = t.get("/auth/me")
    t.restaurant_id = t.get("/restaurants")[0]["id"]
    t.location_id = t.get("/locations")[0]["id"]
    t.tax_cats = {c["code"]: c["id"] for c in t.get("/tax-categories")}
    t.roles = {r["name"]: r["id"] for r in t.get("/roles")}
    return t


SETTINGS = ("counter_mode", "fire_after_payment", "ask_customer_name", "show_floor")


def settings(loc: dict) -> tuple:
    return tuple(loc[k] for k in SETTINGS)


QUICK = (True, True, True, False)
FULL = (False, False, False, True)


@pytest.mark.parametrize("business_type, expected, plan", [
    (None, FULL, "group"),  # tests sign up on POS_SIGNUP_PLAN=group
    ("restaurant", FULL, "group"),
    ("quick_service", QUICK, "group"),
    ("food_truck", QUICK, "group"),
    ("food_cart", QUICK, "solo"),
])
def test_signup_sets_up_the_location_for_its_business_type(client, business_type, expected, plan):
    t = register(client, business_type)
    loc = t.get(f"/locations/{t.location_id}")
    assert loc["business_type"] == (business_type or "restaurant")
    assert settings(loc) == expected
    assert t.get("/subscription")["plan"]["code"] == plan
    term = t.terminal()
    dev = term.get("/devices/current")
    assert dev["location"]["business_type"] == loc["business_type"]
    assert dev["location"]["counter_mode"] is expected[0]


def test_unknown_business_type_is_refused(client):
    r = client.post(f"{API}/auth/register", json={
        "company_name": "X", "restaurant_name": "X", "owner_first_name": "X", "email": "x@example.com",
        "password": "correct-horse-battery", "location_name": "X", "province": "ON", "business_type": "cafe"})
    assert r.status_code == 422


def test_changing_business_type_offers_defaults_and_keeps_settings_otherwise(tenant: Tenant):
    loc = tenant.location_id
    # a new type alone changes nothing else
    out = tenant.patch(f"/locations/{loc}", {"business_type": "food_truck"})
    assert out["business_type"] == "food_truck" and settings(out) == FULL
    # with apply_defaults the type's settings come in; a setting sent with it still wins
    out = tenant.patch(f"/locations/{loc}", {"business_type": "food_truck", "apply_defaults": True,
                                             "show_floor": True})
    assert settings(out) == (True, True, True, True)
    # each setting can be changed on its own
    out = tenant.patch(f"/locations/{loc}", {"fire_after_payment": False})
    assert settings(out) == (True, False, True, True)
    # back to a restaurant with its defaults
    out = tenant.patch(f"/locations/{loc}", {"business_type": "restaurant", "apply_defaults": True})
    assert out["business_type"] == "restaurant" and settings(out) == FULL
    # null for a setting is ignored rather than stored
    out = tenant.patch(f"/locations/{loc}", {"counter_mode": None, "business_type": None})
    assert out["business_type"] == "restaurant" and settings(out) == FULL
    tenant.patch(f"/locations/{loc}", {"business_type": "bakery"}, status=422)


def test_new_location_takes_its_type_defaults(tenant: Tenant):
    loc = tenant.post("/locations", {"restaurant_id": tenant.restaurant_id, "name": "Truck 1", "province": "ON",
                                     "business_type": "food_truck", "ask_customer_name": False}, 201)
    assert loc["business_type"] == "food_truck" and settings(loc) == (True, True, False, False)


@pytest.fixture
def counter(client):
    """A quick service location: menu, a cashier (1234) signed in on a POS, a pickup board."""
    t = register(client, "quick_service")
    m = t.simple_menu()
    t.employee("Server", "1234", first_name="Sam")
    term = t.terminal()
    term.login("1234")
    return {"t": t, "m": m, "term": term}


def burger(m):
    return {"product_id": m["burger"]["id"], "modifiers": [{"modifier_id": m["doneness"]["modifiers"][0]["id"]}]}


def cash(term, order_id: str, amount: int, status: int = 201):
    body = {"client_payment_id": uuid.uuid4().hex, "method": "cash", "amount_cents": amount,
            "tendered_cents": amount + 100}  # cash rounds to 5 cents, so tender a little extra
    return term.post(f"/orders/{order_id}/payments", body, status=status)


def test_counter_order_goes_to_the_kitchen_once_paid(counter):
    term, m = counter["term"], counter["m"]
    order = term.post("/orders", {"channel": "takeout", "dine_option": "here", "customer_name": "Lee",
                                  "items": [burger(m), burger(m)]}, status=201)
    assert order["dine_option"] == "here" and all(i["status"] == "pending" for i in order["items"])
    total = order["total_cents"]  # 2 x 12.50 + HST = 28.25
    assert total == 2825
    # a part payment sends nothing
    r = cash(term, order["id"], 1000)
    assert r["order"]["status"] == "open" and r["order"]["fulfillment_status"] != "in_kitchen"
    assert all(i["status"] == "pending" for i in r["order"]["items"])
    # paying the rest sends the order and closes it; the kitchen works from the ticket
    r = cash(term, order["id"], total - 1000)
    o = r["order"]
    assert o["status"] == "closed" and o["payment_status"] == "paid"
    assert o["fulfillment_status"] == "in_kitchen" and all(i["status"] == "sent" for i in o["items"])
    tickets = term.get(f"/orders/{order['id']}/tickets")
    assert len(tickets) == 1 and tickets[0]["order_number"] == order["order_number"]
    assert tickets[0]["customer_name"] == "Lee" and tickets[0]["dine_option"] == "here"
    actions = [a["action"] for a in counter["t"].get(f"/audit-logs?entity_id={order['id']}")["items"]]
    assert "order.sent" in actions


def test_send_still_works_at_a_counter(counter):
    """Sending before payment stays possible (a manager's choice to start an order early)."""
    term, m = counter["term"], counter["m"]
    order = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, status=201)
    sent = term.post(f"/orders/{order['id']}/send")
    assert sent["fulfillment_status"] == "in_kitchen"
    r = cash(term, order["id"], sent["total_cents"])
    assert r["order"]["status"] == "closed"
    assert len(term.get(f"/orders/{order['id']}/tickets")) == 1  # paying sent nothing twice


def test_restaurant_takeout_is_not_sent_by_payment(tenant: Tenant):
    """Full service keeps its flow: an unsent order stays open after payment, waiting for Send."""
    m = tenant.simple_menu()
    tenant.employee("Server", "1234")
    term = tenant.terminal()
    term.login("1234")
    order = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, status=201)
    r = cash(term, order["id"], order["total_cents"])
    assert r["order"]["status"] == "open" and r["order"]["items"][0]["status"] == "pending"
    assert term.get(f"/orders/{order['id']}/tickets") == []


def test_dine_option_only_on_counter_orders(counter):
    term, m = counter["term"], counter["m"]
    term.post("/orders", {"channel": "dine_in", "dine_option": "here", "items": [burger(m)]}, status=400)
    term.post("/orders", {"channel": "takeout", "dine_option": "patio", "items": [burger(m)]}, status=422)
    order = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, status=201)
    assert order["dine_option"] is None
    order = term.patch(f"/orders/{order['id']}", {"dine_option": "to_go", "customer_name": "Ana"})
    assert order["dine_option"] == "to_go" and order["customer_name"] == "Ana"


def test_solo_plan_limits(client):
    t = register(client, "food_cart")
    sub = t.get("/subscription")
    solo = next(p for p in sub["plans"] if p["code"] == "solo")
    assert sub["plan"]["code"] == "solo" and solo["current"]
    assert (solo["price_cents"], solo["max_devices"], solo["max_staff"], solo["max_locations"]) == (3900, 2, 5, 1)
    t.terminal(name="Till")
    t.terminal(name="Kitchen")
    r = t.client.post(f"{API}/devices/register", headers=t.h, json={
        "name": "Third", "location_id": t.location_id, "capabilities": {"category": "tablet"}})
    assert r.status_code in (402, 403, 409) and "limit" in r.text
    r = t.client.post(f"{API}/locations", headers=t.h, json={"restaurant_id": t.restaurant_id, "name": "Second",
                                                             "province": "ON"})
    assert r.status_code in (402, 403, 409) and "limit" in r.text
    # online ordering is not in Solo
    r = t.client.get(f"{API}/locations/{t.location_id}/storefront", headers=t.h)
    assert r.status_code == 403 and "feature_not_in_plan" in r.text
