"""Café customer displays: a screen facing the customer shows the order a POS terminal is working on."""
from conftest import API, Tenant, new_client, ok
from test_kitchen import Screen


def devices(t: Tenant) -> dict:
    return {d["name"]: d for d in t.get("/devices")}


def test_customer_display_follows_its_pos(tenant: Tenant, client):
    m = tenant.simple_menu()
    tenant.employee("Server", "1234", first_name="Sam")
    till = tenant.terminal(name="Till 1")
    till.login("1234")
    other_till = tenant.terminal(name="Till 2")
    other_till.login("1234")
    screen = Screen(tenant, "customer_display", "Counter screen")

    # not paired yet: a welcome screen that says so
    s = screen.get("/display/current")
    assert s["paired"] is False and s["order"] is None and s["location_name"]
    ds = devices(tenant)
    # only a customer display pairs, and only with a POS terminal at its location
    assert tenant.patch(f"/devices/{ds['Till 2']['id']}", {"paired_pos_id": ds["Till 1"]["id"]},
                        400)["error"]["code"] == "wrong_device_role"
    assert tenant.patch(f"/devices/{ds['Counter screen']['id']}", {"paired_pos_id": ds["Counter screen"]["id"]},
                        400)["error"]["code"] == "invalid_pos"
    d = tenant.patch(f"/devices/{ds['Counter screen']['id']}", {"paired_pos_id": ds["Till 1"]["id"]})
    assert d["paired_pos_id"] == ds["Till 1"]["id"]
    s = screen.get("/display/current")
    assert s["paired"] and s["pos_name"] == "Till 1" and s["stage"] == "idle"

    # the till builds an order: the display shows it, read from the server
    order = till.post("/orders", {"channel": "takeout", "customer_name": "Ana", "items": [
        {"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][1]["id"], "quantity": 2},
        {"product_id": m["burger"]["id"], "modifiers": [{"modifier_id": m["doneness"]["modifiers"][0]["id"]}]}]},
        status=201)
    till.put("/pos/display", {"order_id": order["id"], "stage": "order"}, status=204)
    s = screen.get("/display/current")
    o = s["order"]
    assert s["stage"] == "order" and o["order_number"] == order["order_number"] and o["customer_name"] == "Ana"
    assert [(i["name"], i["variant_name"], i["quantity"], i["line_total_cents"]) for i in o["items"]] == [
        ("Coffee", "Large", 2, 650), ("Burger", None, 1, 1250)]
    assert o["items"][1]["modifiers"] == ["Medium"]
    assert o["total_cents"] == order["total_cents"] and o["subtotal_cents"] == 1900 and o["taxes"]

    # a voided item leaves the display; the other till's activity does not reach it
    burger = order["items"][1]["id"]
    tenant.employee("Manager", "9999", first_name="Mia")
    till.post(f"/orders/{order['id']}/items/{burger}/void", {"reason": "changed mind", "approval": {"pin": "9999"}})
    other = other_till.post("/orders", {"channel": "takeout", "items": [{"product_id": m["beer"]["id"]}]}, status=201)
    other_till.put("/pos/display", {"order_id": other["id"], "stage": "order"}, status=204)
    s = screen.get("/display/current")
    assert [i["name"] for i in s["order"]["items"]] == ["Coffee"] and s["order"]["subtotal_cents"] == 650

    # paying, then done with the change to hand back; then idle again
    till.put("/pos/display", {"order_id": order["id"], "stage": "paying"}, status=204)
    assert screen.get("/display/current")["stage"] == "paying"
    till.put("/pos/display", {"order_id": order["id"], "stage": "done", "change_cents": 265}, status=204)
    s = screen.get("/display/current")
    assert s["stage"] == "done" and s["change_cents"] == 265
    till.put("/pos/display", {"order_id": None, "stage": "idle"}, status=204)
    s = screen.get("/display/current")
    assert s["stage"] == "idle" and s["order"] is None

    # the POS itself may show its own display (a second window on a second monitor)
    till.put("/pos/display", {"order_id": order["id"], "stage": "order"}, status=204)
    assert till.get("/display/current")["order"]["order_number"] == order["order_number"]

    # other roles cannot read it; orders of other tenants cannot be shown; unpairing
    board = Screen(tenant, "display", "Pickup board")
    assert board.get("/display/current", 403)["error"]["code"] == "wrong_device_role"
    assert new_client().get(f"{API}/display/current").status_code == 401
    rival = Tenant(client)
    rival.employee("Server", "1234", first_name="Rex")
    rt = rival.terminal()
    rt.login("1234")
    assert rt.put("/pos/display", {"order_id": order["id"], "stage": "order"}, status=400)["error"]["code"] == \
        "invalid_order"
    tenant.patch(f"/devices/{ds['Counter screen']['id']}", {"unpair": True})
    assert screen.get("/display/current")["paired"] is False
