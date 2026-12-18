import uuid

import pytest

from conftest import Tenant, Terminal


@pytest.fixture
def pos(tenant: Tenant):
    """Menu + a table + a server signed in on a terminal; manager PIN 9999 available for approvals."""
    m = tenant.simple_menu()
    area = tenant.post(f"/locations/{tenant.location_id}/floor-areas", {"name": "Patio"}, 201)
    t1 = tenant.post(f"/locations/{tenant.location_id}/tables", {"label": "T1", "seats": 4, "area_id": area["id"]}, 201)
    t2 = tenant.post(f"/locations/{tenant.location_id}/tables", {"label": "T2", "seats": 2}, 201)
    server = tenant.employee("Server", "1234", first_name="Sam")
    tenant.employee("Manager", "9999", first_name="Mia")
    term = tenant.terminal()
    term.login("1234")
    return {"m": m, "t1": t1, "t2": t2, "term": term, "server": server, "tenant": tenant}


def burger_line(m, *mods, qty=1):
    groups = {g["name"]: g for g in (m["doneness"], m["extras"])}
    ids = [next(x["id"] for g in groups.values() for x in g["modifiers"] if x["name"] == name) for name in mods]
    return {"product_id": m["burger"]["id"], "quantity": qty, "modifiers": [{"modifier_id": i} for i in ids]}


def test_dine_in_order_full_flow(pos):
    term: Terminal = pos["term"]
    m = pos["m"]
    coffee_large = m["coffee"]["variants"][1]["id"]
    order = term.post("/orders", {
        "channel": "dine_in", "table_id": pos["t1"]["id"], "guest_count": 2,
        "items": [burger_line(m, "Medium", "Bacon", qty=2),
                  {"product_id": m["coffee"]["id"], "variant_id": coffee_large, "notes": "oat milk"}]}, status=201)
    # burger 12.50 + bacon 2.50 = 15.00 x2 = 30.00; coffee large 3.25 -> 33.25; HST 13% = 4.3225 -> 4.32
    assert order["order_number"] == 1
    assert (order["subtotal_cents"], order["tax_cents"], order["total_cents"]) == (3325, 432, 3757)
    assert order["taxes"][0]["name"] == "HST"
    burger = order["items"][0]
    assert burger["modifiers_cents"] == 250 and [x["name"] for x in burger["modifiers"]] == ["Medium", "Bacon"]
    assert burger["status"] == "pending"

    tables = {t["label"]: t for t in term.get("/pos/tables")}
    assert tables["T1"]["status"] == "occupied" and tables["T1"]["open_orders"][0]["server_name"] == "Sam"
    assert tables["T2"]["status"] == "available"

    # edit unsent item, then send
    order = term.patch(f"/orders/{order['id']}/items/{burger['id']}", {"quantity": 1})
    assert order["subtotal_cents"] == 1500 + 325
    order = term.post(f"/orders/{order['id']}/send")
    assert all(i["status"] == "sent" and i["sent_at"] for i in order["items"])
    term.post(f"/orders/{order['id']}/send", status=409)
    # sent items cannot be removed or edited
    term.delete(f"/orders/{order['id']}/items/{burger['id']}", status=409)
    term.patch(f"/orders/{order['id']}/items/{burger['id']}", {"quantity": 3}, status=409)
    # add a round of drinks later
    order = term.post(f"/orders/{order['id']}/items", {"items": [{"product_id": m["beer"]["id"], "quantity": 2}]})
    assert order["subtotal_cents"] == 1825 + 1600
    # cannot close with a balance (payments arrive in Phase 2)
    term.post(f"/orders/{order['id']}/close", status=409)


def test_modifier_and_variant_rules(pos):
    term, m = pos["term"], pos["m"]
    def bad(item, code):
        r = term.client.post("/api/v1/orders", headers=term.h, json={"channel": "takeout", "items": [item]})
        assert r.status_code == 400, r.text
        assert r.json()["error"]["code"] == code
    bad(burger_line(m), "modifier_required")
    bad(burger_line(m, "Medium", "Well done"), "modifier_too_many")
    bad({"product_id": m["coffee"]["id"]}, "variant_required")
    bad({"product_id": m["beer"]["id"], "variant_id": m["coffee"]["variants"][0]["id"]}, "variant_unavailable")
    bad({"product_id": m["burger"]["id"], "modifiers": [{"modifier_id": str(uuid.uuid4())}]}, "modifier_invalid")
    bad({"product_id": str(uuid.uuid4())}, "product_unavailable")


def test_idempotent_create(pos):
    term = pos["term"]
    body = {"channel": "takeout", "client_order_id": "term1-000001", "customer_name": "Lee"}
    a = term.post("/orders", body, status=201)
    b = term.post("/orders", body, status=200)
    assert a["id"] == b["id"] and a["order_number"] == b["order_number"]
    c = term.post("/orders", {**body, "client_order_id": "term1-000002"}, status=201)
    assert c["order_number"] == a["order_number"] + 1


def test_unavailable_channel_and_table_rules(pos):
    term = pos["term"]
    term.post("/orders", {"channel": "delivery"}, status=400)
    term.post("/orders", {"channel": "takeout", "table_id": pos["t1"]["id"]}, status=400)
    pos["tenant"].patch(f"/tables/{pos['t2']['id']}", {"out_of_service": True})
    term.post("/orders", {"channel": "dine_in", "table_id": pos["t2"]["id"]}, status=400)


def test_void_item_requires_manager_approval(pos):
    term, m = pos["term"], pos["m"]
    order = term.post("/orders", {"channel": "takeout", "items": [{"product_id": m["beer"]["id"]}]}, status=201)
    term.post(f"/orders/{order['id']}/send")
    item_id = order["items"][0]["id"]
    r = term.client.post(f"/api/v1/orders/{order['id']}/items/{item_id}/void", headers=term.h,
                         json={"reason": "spilled"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "approval_required"
    r = term.client.post(f"/api/v1/orders/{order['id']}/items/{item_id}/void", headers=term.h,
                         json={"reason": "spilled", "approval": {"pin": "1234"}})  # server's own PIN: no
    assert r.status_code == 403 and r.json()["error"]["code"] == "approval_invalid"
    order = term.post(f"/orders/{order['id']}/items/{item_id}/void",
                      {"reason": "spilled", "approval": {"pin": "9999"}})
    assert order["items"][0]["status"] == "voided" and order["total_cents"] == 0
    logs = pos["tenant"].get("/audit-logs", params={"action": "order.item_voided"})["items"]
    assert logs and logs[0]["data"]["reason"] == "spilled"


def test_full_comp_discount_then_close(pos):
    term, m = pos["term"], pos["m"]
    order = term.post("/orders", {"channel": "takeout", "items": [{"product_id": m["beer"]["id"]}]}, status=201)
    term.post(f"/orders/{order['id']}/discount", {"type": "percent", "value": "10", "reason": "regular"}, status=403)
    order = term.post(f"/orders/{order['id']}/discount",
                      {"type": "percent", "value": "10", "reason": "regular", "approval": {"pin": "9999"}})
    assert (order["discount_cents"], order["tax_cents"], order["total_cents"]) == (80, 94, 814)  # 720 * 13% = 93.6
    order = term.post(f"/orders/{order['id']}/discount",
                      {"type": "amount", "value": "800", "reason": "comp", "approval": {"pin": "9999"}})
    assert order["total_cents"] == 0
    term.post(f"/orders/{order['id']}/close", status=409)  # unsent items
    term.post(f"/orders/{order['id']}/send")
    order = term.post(f"/orders/{order['id']}/close")
    assert order["status"] == "closed" and order["payment_status"] == "paid"
    term.post(f"/orders/{order['id']}/items", {"items": [{"product_id": m["beer"]["id"]}]}, status=409)


def test_hold_resume_void_and_table_release(pos):
    term = pos["term"]
    order = term.post("/orders", {"channel": "dine_in", "table_id": pos["t1"]["id"]}, status=201)
    assert term.post(f"/orders/{order['id']}/hold")["status"] == "held"
    held = term.get("/orders", params={"status": ["held"]})
    assert held["total"] == 1
    assert term.post(f"/orders/{order['id']}/resume")["status"] == "open"
    order = term.post(f"/orders/{order['id']}/void", {"reason": "walked out", "approval": {"pin": "9999"}})
    assert order["status"] == "voided"
    tables = {t["label"]: t for t in term.get("/pos/tables")}
    assert tables["T1"]["status"] == "available"


def test_transfer_and_visibility(pos):
    tenant, term = pos["tenant"], pos["term"]
    other = tenant.employee("Server", "5678", first_name="Kim")
    order = term.post("/orders", {"channel": "dine_in", "table_id": pos["t1"]["id"]}, status=201)
    # a second server on another terminal cannot see Sam's order
    t2 = tenant.terminal(name="Till 2")
    t2.login("5678")
    t2.get(f"/orders/{order['id']}", status=404)
    assert t2.get("/orders")["total"] == 0
    # manager-approved transfer to Kim, moving to T2
    moved = term.post(f"/orders/{order['id']}/transfer", {
        "server_employee_id": other["id"], "table_id": pos["t2"]["id"], "approval": {"pin": "9999"}})
    assert moved["server_employee_id"] == other["id"] and moved["table_id"] == pos["t2"]["id"]
    assert t2.get(f"/orders/{order['id']}")["id"] == order["id"]
    # managers see everything at their location
    mgr = tenant.terminal(name="Office")
    mgr.login("9999")
    assert mgr.get("/orders")["total"] == 1


def test_admin_scope_cannot_create_orders_but_can_read(pos):
    tenant, term = pos["tenant"], pos["term"]
    term.post("/orders", {"channel": "takeout"}, status=201)
    tenant.post("/orders", {"channel": "takeout"}, status=403)
    assert tenant.get("/orders", params={"location_id": tenant.location_id})["total"] == 1


def test_menu_changes_do_not_alter_existing_orders(pos):
    tenant, term, m = pos["tenant"], pos["term"], pos["m"]
    order = term.post("/orders", {"channel": "takeout", "items": [{"product_id": m["beer"]["id"]}]}, status=201)
    tenant.patch(f"/products/{m['beer']['id']}", {"name": "Craft Lager", "base_price_cents": 950})
    tenant.delete(f"/products/{m['beer']['id']}")
    again = term.get(f"/orders/{order['id']}")
    assert again["items"][0]["name"] == "Lager" and again["items"][0]["unit_price_cents"] == 800
    assert again["items"][0]["product_id"] is None


def test_pos_staff_lists_only_order_takers_here(pos):
    tenant, term = pos["tenant"], pos["term"]
    tenant.employee("Kitchen", "7777", first_name="Kai")  # no orders.create
    other = tenant.post("/locations", {"restaurant_id": tenant.restaurant_id, "name": "Uptown", "province": "ON"}, 201)
    tenant.employee("Server", "8888", first_name="Uma", location_ids=[other["id"]])
    names = {s["name"] for s in term.get("/pos/staff")}
    assert names == {"Olive Owner", "Sam", "Mia"}
