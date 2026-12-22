import base64
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, text

from app.core.deps import utcnow
from app.modules.kitchen import printing
from app.modules.kitchen.realtime import Hub
from conftest import API, Tenant, Terminal, new_client, ok


class Screen:
    """A kitchen screen or pickup board: device cookie only, no PIN."""

    def __init__(self, tenant: Tenant, role: str, name: str = "Line"):
        self.client = new_client()
        ok(self.client.post(f"{API}/devices/register", headers=tenant.h,
                            json={"name": name, "location_id": tenant.location_id, "role": role}), 201)

    def get(self, path, status=200, **kw):
        return ok(self.client.get(API + path, **kw), status)

    def post(self, path, json=None, status=200):
        return ok(self.client.post(API + path, json=json), status)

    def put(self, path, json=None, status=200):
        return ok(self.client.put(API + path, json=json), status)


@pytest.fixture
def kitchen(tenant: Tenant):
    """Grill + Beverage stations; Mains -> Grill, Drinks -> Beverage, Lager -> not sent to the kitchen.
    A server (1234) on a POS, a manager (9999), a KDS and a pickup board."""
    m = tenant.simple_menu()
    loc = tenant.location_id
    stations = tenant.get(f"/kitchen-stations?location_id={loc}")
    assert [s["name"] for s in stations] == ["Kitchen"] and stations[0]["is_default"]
    grill = tenant.post("/kitchen-stations", {"location_id": loc, "name": "Grill", "kind": "grill",
                                              "sort_order": 1}, 201)
    bev = tenant.post("/kitchen-stations", {"location_id": loc, "name": "Beverage", "kind": "beverage",
                                            "sort_order": 2}, 201)
    tenant.put(f"/locations/{loc}/kitchen-routes", {"routes": [
        {"category_id": m["mains"]["id"], "station_id": grill["id"]},
        {"category_id": m["drinks"]["id"], "station_id": bev["id"]},
        {"product_id": m["beer"]["id"], "station_id": None},
    ]})
    tenant.employee("Server", "1234", first_name="Sam")
    tenant.employee("Manager", "9999", first_name="Mia")
    term = tenant.terminal()
    term.login("1234")
    kds = Screen(tenant, "kds", "Line 1")
    board = Screen(tenant, "display", "Pickup board")
    expo = Screen(tenant, "expo", "Pass")
    return {"m": m, "t": tenant, "term": term, "kds": kds, "board": board, "expo": expo, "grill": grill, "bev": bev,
            "default": stations[0]}


def burger(m, notes=None):
    return {"product_id": m["burger"]["id"], "notes": notes,
            "modifiers": [{"modifier_id": m["doneness"]["modifiers"][0]["id"]},
                          {"modifier_id": m["extras"]["modifiers"][0]["id"]}]}


def coffee(m):
    return {"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][1]["id"]}


def fire(term: Terminal, m, *items, channel="takeout", rush=False, name="Lee Chan") -> dict:
    order = term.post("/orders", {"channel": channel, "customer_name": name,
                                  "items": list(items) or [burger(m), coffee(m)]}, status=201)
    return term.post(f"/orders/{order['id']}/send", {"rush": rush})


def test_send_routes_items_to_stations(kitchen):
    k, m = kitchen, kitchen["m"]
    order = fire(k["term"], m, burger(m, "no onions"), coffee(m), {"product_id": m["beer"]["id"]})
    assert order["fulfillment_status"] == "in_kitchen"
    tickets = k["kds"].get("/kds/tickets")
    assert sorted(t["station_name"] for t in tickets) == ["Beverage", "Grill"]  # beer skips the kitchen
    grill = next(t for t in tickets if t["station_name"] == "Grill")
    assert grill["order_number"] == order["order_number"] and grill["channel"] == "takeout"
    assert grill["customer_name"] == "Lee Chan" and grill["server_name"] == "Sam"
    it = grill["items"][0]
    assert (it["name"], it["quantity"], it["modifiers"], it["notes"]) == ("Burger", 1, ["Medium", "Bacon"],
                                                                         "no onions")
    # station filter
    only = k["kds"].get(f"/kds/tickets?station_id={k['bev']['id']}")
    assert [t["station_name"] for t in only] == ["Beverage"]
    assert only[0]["items"][0]["variant_name"] == "Large"
    # the POS sees the same tickets on the order
    assert len(k["term"].get(f"/orders/{order['id']}/tickets")) == 2


def test_product_rule_beats_category_and_default_catches_the_rest(kitchen):
    k, m, t = kitchen, kitchen["m"], kitchen["t"]
    fries = t.post("/products", {"restaurant_id": t.restaurant_id, "tax_category_id": t.tax_cats["food"],
                                 "name": "Fries", "base_price_cents": 500}, 201)
    t.post(f"/menus/{m['menu']['id']}/categories", {"name": "Sides", "product_ids": [fries["id"]]}, 201)
    routes = t.get(f"/locations/{t.location_id}/kitchen-routes")
    routes.append({"product_id": m["coffee"]["id"], "station_id": k["grill"]["id"]})
    t.put(f"/locations/{t.location_id}/kitchen-routes", {"routes": routes})
    fire(k["term"], m, coffee(m), {"product_id": fries["id"]})
    names = sorted(x["station_name"] for x in k["kds"].get("/kds/tickets"))
    assert names == ["Grill", "Kitchen"]  # coffee by its product rule; fries (no rule) to the default


def test_kds_flow_bump_ready_board_and_pickup(kitchen):
    k, m = kitchen, kitchen["m"]
    order = fire(k["term"], m)
    board = k["board"].get("/board")
    assert [e["order_number"] for e in board["preparing"]] == [order["order_number"]] and board["ready"] == []
    assert board["preparing"][0]["name"] is None  # names hidden by default
    grill, bev = sorted(k["kds"].get("/kds/tickets"), key=lambda t: t["station_name"])[::-1]
    started = k["kds"].post(f"/kds/tickets/{grill['id']}/start")
    assert started["status"] == "preparing" and started["started_at"]
    toggled = k["kds"].post(f"/kds/tickets/{grill['id']}/items/{grill['items'][0]['id']}/toggle")
    assert toggled["items"][0]["status"] == "ready"
    done = k["kds"].post(f"/kds/tickets/{grill['id']}/bump")
    assert done["status"] == "done" and done["done_at"]
    assert k["term"].get(f"/orders/{order['id']}")["fulfillment_status"] == "in_kitchen"  # beverage still open
    k["kds"].post(f"/kds/tickets/{bev['id']}/bump")
    o = k["term"].get(f"/orders/{order['id']}")
    assert o["fulfillment_status"] == "ready" and o["ready_at"]
    assert k["kds"].get("/kds/tickets") == []
    assert len(k["kds"].get("/kds/tickets?view=done")) == 2
    board = k["board"].get("/board")
    assert board["preparing"] == [] and [e["order_number"] for e in board["ready"]] == [order["order_number"]]
    assert [e["order_number"] for e in k["term"].get("/pos/kitchen/ready")] == [order["order_number"]]
    # first names only, when the location turns names on
    k["t"].put(f"/locations/{k['t'].location_id}/kitchen-settings",
               {"warn_after_minutes": 5, "late_after_minutes": 10, "board_show_names": True})
    assert k["board"].get("/board")["ready"][0]["name"] == "Lee"
    # recall puts it back in the kitchen
    k["kds"].post(f"/kds/tickets/{bev['id']}/recall")
    assert k["term"].get(f"/orders/{order['id']}")["fulfillment_status"] == "in_kitchen"
    k["kds"].post(f"/kds/tickets/{bev['id']}/recall", status=409)
    k["kds"].post(f"/kds/tickets/{bev['id']}/bump")
    # handed over
    k["term"].post(f"/orders/{order['id']}/picked-up", status=204)
    assert k["term"].get(f"/orders/{order['id']}")["fulfillment_status"] == "picked_up"
    assert k["board"].get("/board")["ready"] == [] and k["term"].get("/pos/kitchen/ready") == []
    k["term"].post(f"/orders/{order['id']}/picked-up", status=409)
    # a later send puts it back in the kitchen
    k["term"].post(f"/orders/{order['id']}/items", {"items": [coffee(m)]})
    assert k["term"].post(f"/orders/{order['id']}/send")["fulfillment_status"] == "in_kitchen"
    assert k["kds"].get("/kds/tickets")[0]["fire_number"] == 2


def test_pickup_requires_ready(kitchen):
    k, m = kitchen, kitchen["m"]
    order = fire(k["term"], m)
    k["term"].post(f"/orders/{order['id']}/picked-up", status=409)


def test_rush_orders_jump_the_queue(kitchen):
    k, m = kitchen, kitchen["m"]
    first = fire(k["term"], m, burger(m))
    second = fire(k["term"], m, burger(m), rush=True)
    tickets = k["kds"].get(f"/kds/tickets?station_id={k['grill']['id']}")
    assert [t["order_number"] for t in tickets] == [second["order_number"], first["order_number"]]
    assert tickets[0]["priority"]
    k["term"].post(f"/orders/{first['id']}/rush", {"priority": True}, status=204)
    assert all(t["priority"] for t in k["kds"].get("/kds/tickets"))
    k["kds"].post(f"/kds/tickets/{tickets[0]['id']}/priority", {"priority": False})
    tickets = k["kds"].get(f"/kds/tickets?station_id={k['grill']['id']}")
    assert tickets[0]["order_number"] == first["order_number"]


def test_voids_reach_the_kitchen(kitchen):
    k, m = kitchen, kitchen["m"]
    order = fire(k["term"], m)
    burger_item = next(i for i in order["items"] if i["name"] == "Burger")
    k["term"].post(f"/orders/{order['id']}/items/{burger_item['id']}/void",
                   {"reason": "Customer changed mind", "approval": {"pin": "9999"}})
    tickets = k["kds"].get("/kds/tickets")
    assert [t["station_name"] for t in tickets] == ["Beverage"]  # the grill ticket had only the burger
    voided = [t for t in k["term"].get(f"/orders/{order['id']}/tickets") if t["status"] == "voided"]
    assert voided[0]["items"][0]["status"] == "voided"
    # voiding the order clears the rest of its tickets
    order2 = fire(k["term"], m)
    k["term"].post(f"/orders/{order2['id']}/void", {"reason": "Walked out", "approval": {"pin": "9999"}})
    assert all(t["order_id"] != order2["id"] for t in k["kds"].get("/kds/tickets"))
    assert k["term"].get(f"/orders/{order2['id']}")["fulfillment_status"] == "none"


def test_device_roles_are_enforced(kitchen, tenant: Tenant):
    k = kitchen
    k["kds"].get("/kds/config")
    k["board"].get("/kds/config", status=403)  # a customer-facing board cannot work tickets
    k["board"].post(f"/kds/tickets/{uuid.uuid4()}/bump", status=403)
    k["kds"].get("/board")  # a kitchen screen may show the board
    assert k["term"].client.get(f"{API}/kds/config").status_code == 403  # POS cookie
    assert k["term"].client.get(f"{API}/kds/tickets").status_code == 403
    assert new_client().get(f"{API}/kds/tickets").status_code == 401
    # kitchen screens cannot be used to sign in staff
    r = k["kds"].client.post(f"{API}/auth/pin-login", json={"pin": "1234"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "wrong_device_role"
    cfg = k["kds"].get("/kds/config")
    assert [s["name"] for s in cfg["stations"]] == ["Kitchen", "Grill", "Beverage"]
    assert cfg["settings"]["late_after_minutes"] == 12


def test_kitchen_is_tenant_isolated(kitchen, client):
    k, m = kitchen, kitchen["m"]
    fire(k["term"], m)
    other = Tenant(new_client())
    other_kds = Screen(other, "kds")
    assert other_kds.get("/kds/tickets") == []
    ticket = k["kds"].get("/kds/tickets")[0]
    other_kds.post(f"/kds/tickets/{ticket['id']}/bump", status=404)
    other.get(f"/kitchen-stations?location_id={k['t'].location_id}", status=404)
    other.patch(f"/kitchen-stations/{k['grill']['id']}", {"name": "Mine"}, status=404)


def test_station_admin_rules(kitchen):
    k, t = kitchen, kitchen["t"]
    t.post("/kitchen-stations", {"location_id": t.location_id, "name": "grill"}, 409)
    t.patch(f"/kitchen-stations/{k['default']['id']}", {"is_active": False}, 409)
    t.delete(f"/kitchen-stations/{k['default']['id']}", 409)
    t.put(f"/locations/{t.location_id}/kitchen-routes", {"routes": [
        {"category_id": k["m"]["mains"]["id"], "station_id": str(uuid.uuid4())}]}, 400)
    t.put(f"/locations/{t.location_id}/kitchen-settings",
          {"warn_after_minutes": 10, "late_after_minutes": 5}, 422)
    # open tickets move to the default station when their station is deleted
    fire(k["term"], k["m"], burger(k["m"]))
    t.delete(f"/kitchen-stations/{k['grill']['id']}")
    assert [x["station_name"] for x in k["kds"].get("/kds/tickets")] == ["Kitchen"]
    # an inactive station's items fall back to the default
    t.patch(f"/kitchen-stations/{k['bev']['id']}", {"is_active": False})
    fire(k["term"], k["m"], coffee(k["m"]))
    assert {x["station_name"] for x in k["kds"].get("/kds/tickets")} == {"Kitchen"}
    roles = {r["name"]: r["permissions"] for r in t.get("/roles")}
    assert "kitchen.manage" in roles["Manager"] and "kitchen.manage" not in roles["Cashier"]


# ---------------- cloud printers ----------------
def basic(user: str, pw: str) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


def add_printer(t: Tenant, station_id: str, protocol: str, width=80) -> dict:
    setup = t.post("/kitchen-printers", {"location_id": t.location_id, "name": f"{protocol} printer",
                                         "protocol": protocol, "paper_width_mm": width}, 201)
    t.patch(f"/kitchen-stations/{station_id}", {"printer_id": setup["printer"]["id"]})
    return setup


def test_star_cloudprnt_prints_tickets(kitchen):
    k, m, t = kitchen, kitchen["m"], kitchen["t"]
    setup = add_printer(t, k["grill"]["id"], "star_cloudprnt")
    assert setup["server_url"].endswith("/api/v1/print/star") and setup["username"] == setup["printer"]["id"]
    auth = basic(setup["username"], setup["password"])
    c = new_client()
    poll = {"status": "23 6 0 0 0 0 0 0 0 ", "printerMAC": "00:11:62:aa:bb:cc", "statusCode": "200%20OK",
            "printingInProgress": False}
    assert ok(c.post(f"{API}/print/star", json=poll, headers=auth)) == {"jobReady": False}
    assert c.post(f"{API}/print/star", json=poll, headers=basic(setup["username"], "wrong")).status_code == 401
    assert c.post(f"{API}/print/star", json=poll).status_code == 401
    order = fire(k["term"], m, burger(m, "no onions"), rush=True)
    r = ok(c.post(f"{API}/print/star", json=poll, headers=auth))
    assert r["jobReady"] and r["mediaTypes"] == ["text/plain"]
    body = c.get(f"{API}/print/star", params={"type": "text/plain", "token": r["jobToken"],
                                              "mac": "00:11:62:aa:bb:cc"}, headers=auth)
    assert body.status_code == 200 and body.headers["content-type"].startswith("text/plain")
    chit = body.text
    assert "*** RUSH ***" in chit and "GRILL" in chit and f"#{order['order_number']}" in chit
    assert "1 X BURGER" in chit and "- Medium" in chit and "* no onions" in chit
    assert max(len(line) for line in chit.splitlines()) <= 48
    assert ok(c.post(f"{API}/print/star", json=poll, headers=auth)) == {"jobReady": False}  # in flight
    assert c.delete(f"{API}/print/star", params={"code": "200 OK", "token": r["jobToken"]},
                    headers=auth).status_code == 200
    jobs = t.get(f"/kitchen-printers/{setup['printer']['id']}/jobs")
    assert jobs[0]["status"] == "done" and jobs[0]["kind"] == "ticket" and jobs[0]["attempts"] == 1
    printer = t.get(f"/kitchen-printers?location_id={t.location_id}")[0]
    assert printer["online"] and printer["device_mac"] == "00:11:62:aa:bb:cc" and printer["last_status"] == "200 OK"
    # a failed print is offered again
    ticket = k["kds"].get("/kds/tickets")[0]
    k["kds"].post(f"/kds/tickets/{ticket['id']}/reprint", status=204)
    r = ok(c.post(f"{API}/print/star", json=poll, headers=auth))
    assert "(REPRINT)" in c.get(f"{API}/print/star", params={"token": r["jobToken"]}, headers=auth).text
    c.delete(f"{API}/print/star", params={"code": "520 Paper empty", "token": r["jobToken"]}, headers=auth)
    again = ok(c.post(f"{API}/print/star", json=poll, headers=auth))
    assert again["jobToken"] == r["jobToken"]
    # rotating the secret locks the old one out
    new = t.post(f"/kitchen-printers/{setup['printer']['id']}/rotate-secret")
    assert c.post(f"{API}/print/star", json=poll, headers=auth).status_code == 401
    assert c.post(f"{API}/print/star", json=poll, headers=basic(new["username"], new["password"])).status_code == 200


def test_star_without_token_and_stale_claims(kitchen):
    k, m, t = kitchen, kitchen["m"], kitchen["t"]
    setup = add_printer(t, k["grill"]["id"], "star_cloudprnt", width=58)
    auth = basic(setup["username"], setup["password"])
    c = new_client()
    fire(k["term"], m, burger(m))
    body = c.get(f"{API}/print/star", headers=auth)  # older firmware: no token
    assert body.status_code == 200 and max(len(x) for x in body.text.splitlines()) <= 32
    # never confirmed: after the claim goes stale it is offered again
    owner = create_engine("postgresql+psycopg://pos_owner:pos_owner@localhost:5432/restaurant_pos_test")
    with owner.begin() as conn:
        conn.execute(text("UPDATE print_jobs SET claimed_at = :ts"), {"ts": utcnow() - timedelta(minutes=5)})
    assert ok(c.post(f"{API}/print/star", json={}, headers=auth))["jobReady"]
    c.delete(f"{API}/print/star", params={"code": "200 OK"}, headers=auth)
    with owner.begin() as conn:
        assert conn.execute(text("SELECT status, attempts FROM print_jobs")).one() == ("done", 1)
    owner.dispose()


def test_epson_server_direct_print(kitchen):
    k, m, t = kitchen, kitchen["m"], kitchen["t"]
    setup = add_printer(t, k["bev"]["id"], "epson_sdp")
    assert setup["server_url"].endswith("/print/epson")
    auth = basic(setup["username"], setup["password"])
    c = new_client()
    idle = c.post(f"{API}/print/epson", data={"ConnectionType": "GetRequest", "ID": "bar", "Name": "TM-m30"},
                  headers=auth)
    assert idle.status_code == 200 and idle.content == b""
    order = fire(k["term"], m, coffee(m))
    r = c.post(f"{API}/print/epson", data={"ConnectionType": "GetRequest", "ID": "bar"}, headers=auth)
    xml = r.text
    assert r.headers["content-type"].startswith("text/xml")
    assert "<PrintRequestInfo" in xml and "<epos-print" in xml and "<cut " in xml
    assert f"#{order['order_number']}" in xml and "BEVERAGE" in xml and "Coffee (Large)" in xml
    job_id = xml.split("<printjobid>")[1].split("</printjobid>")[0]
    # nothing else waiting
    assert c.post(f"{API}/print/epson", data={"ConnectionType": "GetRequest"}, headers=auth).content == b""
    result = (f'<?xml version="1.0" encoding="UTF-8"?><PrintResponseInfo Version="2.00"><ePOSPrint><Parameter>'
              f'<devid>local_printer</devid><printjobid>{job_id}</printjobid></Parameter><PrintResponse>'
              f'<response success="true" code="" status="251658262" battery="0" '
              f'xmlns="http://www.epson-pos.com/schemas/2011/03/epos-print"/></PrintResponse></ePOSPrint>'
              f'</PrintResponseInfo>')
    r = c.post(f"{API}/print/epson", data={"ConnectionType": "SetResponse", "ResponseFile": result}, headers=auth)
    assert r.status_code == 200
    jobs = t.get(f"/kitchen-printers/{setup['printer']['id']}/jobs")
    assert jobs[0]["status"] == "done"
    # a hostile XML document is refused by the parser, not expanded
    bomb = ('<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]>'
            '<PrintResponseInfo>&lol2;</PrintResponseInfo>')
    assert c.post(f"{API}/print/epson", data={"ConnectionType": "SetResponse", "ResponseFile": bomb},
                  headers=auth).status_code == 200
    # the Star endpoint refuses an Epson printer
    assert c.post(f"{API}/print/star", json={}, headers=auth).status_code == 400


def test_void_slips_and_test_prints(kitchen):
    k, m, t = kitchen, kitchen["m"], kitchen["t"]
    setup = add_printer(t, k["grill"]["id"], "star_cloudprnt")
    auth = basic(setup["username"], setup["password"])
    c = new_client()
    order = fire(k["term"], m, burger(m), coffee(m))
    item = next(i for i in order["items"] if i["name"] == "Burger")
    k["term"].post(f"/orders/{order['id']}/items/{item['id']}/void",
                   {"reason": "Wrong item", "approval": {"pin": "9999"}})
    kinds = [j["kind"] for j in t.get(f"/kitchen-printers/{setup['printer']['id']}/jobs")]
    assert sorted(kinds) == ["ticket", "void"]
    texts = []
    for _ in range(2):
        r = ok(c.post(f"{API}/print/star", json={}, headers=auth))
        texts.append(c.get(f"{API}/print/star", params={"token": r["jobToken"]}, headers=auth).text)
        c.delete(f"{API}/print/star", params={"code": "200 OK", "token": r["jobToken"]}, headers=auth)
    assert "*** VOID ***" in texts[1] and "1 x Burger" in texts[1]
    t.post(f"/kitchen-printers/{setup['printer']['id']}/test", status=201)
    r = ok(c.post(f"{API}/print/star", json={}, headers=auth))
    assert "TEST PRINT" in c.get(f"{API}/print/star", params={"token": r["jobToken"]}, headers=auth).text
    # turned-off printers get nothing and are refused
    t.patch(f"/kitchen-printers/{setup['printer']['id']}", {"is_active": False})
    assert c.post(f"{API}/print/star", json={}, headers=auth).status_code == 403


def test_printers_are_tenant_isolated(kitchen):
    k, t = kitchen, kitchen["t"]
    setup = add_printer(t, k["grill"]["id"], "star_cloudprnt")
    other = Tenant(new_client())
    other.get(f"/kitchen-printers/{setup['printer']['id']}/jobs", status=404)
    other.post("/kitchen-stations", {"location_id": other.location_id, "name": "Grill",
                                     "printer_id": setup["printer"]["id"]}, 400)
    # an unknown printer id is just a failed login
    c = new_client()
    assert c.post(f"{API}/print/star", json={}, headers=basic(str(uuid.uuid4()), "x")).status_code == 401
    assert c.post(f"{API}/print/star", json={}, headers=basic("not-a-uuid", "x")).status_code == 401


# ---------------- reporting ----------------
def test_kitchen_performance(kitchen):
    k, m, t = kitchen, kitchen["m"], kitchen["t"]
    a = fire(k["term"], m, burger(m), burger(m))
    fire(k["term"], m, coffee(m))
    for tk in k["kds"].get("/kds/tickets"):
        if tk["order_id"] == a["id"]:
            k["kds"].post(f"/kds/tickets/{tk['id']}/bump")
    owner = create_engine("postgresql+psycopg://pos_owner:pos_owner@localhost:5432/restaurant_pos_test")
    with owner.begin() as conn:  # make the grill ticket 20 minutes long (late) and the beverage one open and late
        conn.execute(text("UPDATE kitchen_tickets SET fired_at = done_at - interval '20 minutes' "
                          "WHERE status = 'done'"))
        conn.execute(text("UPDATE kitchen_tickets SET fired_at = now() - interval '15 minutes' "
                          "WHERE status = 'new'"))
    owner.dispose()
    since = (utcnow() - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    perf = t.get(f"/kitchen/performance?location_id={t.location_id}&since={since}")
    assert perf["total"]["tickets"] == 1 and perf["total"]["items"] == 2 and perf["total"]["late"] == 1
    assert round(perf["total"]["avg_seconds"]) == 1200
    assert [s["label"] for s in perf["stations"]] == ["Grill"]
    assert perf["products"][0]["label"] == "Burger" and perf["products"][0]["items"] == 2
    assert len(perf["hours"]) == 1
    assert perf["open_tickets"] == 1 and perf["open_late"] == 1
    t.get(f"/kitchen/performance?location_id={t.location_id}&since=2026-01-01T00:00:00Z"
          f"&until=2026-12-01T00:00:00Z", status=400)


# ---------------- rendering & realtime units ----------------
def test_text_wrapping_and_xml_escaping():
    doc = [{"text": "2 x " + "Very long product name " * 4, "size": "normal", "align": "left"},
           {"text": "Fish & <Chips>", "size": "large", "align": "center"}]
    out = printing.to_text(doc, 58)
    assert all(len(x) <= 32 for x in out.splitlines())
    xml = printing.to_epos_xml(doc, 80)
    assert "Fish &amp; &lt;Chips&gt;" in xml and 'dw="true"' in xml


def test_hub_dispatches_by_location():
    import asyncio

    async def run():
        hub = Hub()
        hub._ensure_started = lambda: None  # no database listener in this unit test
        a, b = uuid.uuid4(), uuid.uuid4()
        qa, qb = hub.subscribe(a), hub.subscribe(b)
        hub.dispatch(f'{{"loc": "{a}", "topic": "kitchen"}}')
        hub.dispatch("not json")
        assert qa.get_nowait() == "kitchen" and qb.empty()
        hub.unsubscribe(a, qa)
        hub.dispatch(f'{{"loc": "{a}", "topic": "orders"}}')
        assert qa.empty()

    asyncio.run(run())


def test_events_stream_requires_a_registered_device(client):
    assert client.get(f"{API}/events").status_code == 401


# ---------------- printers attached to a terminal (USB / Bluetooth) ----------------
def device_id(t: Tenant, name: str) -> str:
    return next(d["id"] for d in t.get("/devices") if d["name"] == name)


def test_terminal_printer_relay(kitchen):
    k, m, t = kitchen, kitchen["m"], kitchen["t"]
    kds_id = device_id(t, "Line 1")
    # the board cannot relay; a terminal is required; cloud printers cannot name one
    t.post("/kitchen-printers", {"location_id": t.location_id, "name": "USB", "protocol": "terminal",
                                 "relay_device_id": device_id(t, "Pickup board")}, 400)
    t.post("/kitchen-printers", {"location_id": t.location_id, "name": "USB", "protocol": "terminal"}, 422)
    t.post("/kitchen-printers", {"location_id": t.location_id, "name": "X", "protocol": "star_cloudprnt",
                                 "relay_device_id": kds_id}, 422)
    setup = t.post("/kitchen-printers", {"location_id": t.location_id, "name": "Grill USB", "protocol": "terminal",
                                         "relay_device_id": kds_id, "command_set": "escpos"}, 201)
    assert setup["password"] is None and setup["server_url"] is None
    pid = setup["printer"]["id"]
    t.post(f"/kitchen-printers/{pid}/rotate-secret", status=409)
    t.patch(f"/kitchen-stations/{k['grill']['id']}", {"printer_id": pid})

    relay = k["kds"]
    assert [p["name"] for p in relay.get("/device-print/printers")] == ["Grill USB"]
    assert k["term"].client.get(f"{API}/device-print/printers").json() == []  # the POS relays nothing
    assert k["board"].client.get(f"{API}/device-print/printers").status_code == 403
    assert relay.client.post(f"{API}/device-print/printers/{pid}/next").status_code == 204

    relay.post(f"/device-print/printers/{pid}/status", {"connected": True, "connection": "USB"}, status=204)
    printer = t.get(f"/kitchen-printers?location_id={t.location_id}")[0]
    assert printer["online"] and printer["last_status"] == "Connected (USB)"

    order = fire(k["term"], m, burger(m, "sans oignons, bien cuit"))
    job = relay.post(f"/device-print/printers/{pid}/next")
    data = base64.b64decode(job["data_base64"])
    assert data.startswith(b"\x1b@") and data.endswith(b"\x1dV\x42\x00")  # init ... cut
    assert f"#{order['order_number']}".encode() in data and b"1 x Burger" in data
    assert "bien cuit".encode("cp1252") in data
    assert relay.client.post(f"{API}/device-print/printers/{pid}/next").status_code == 204  # claimed
    # another terminal cannot see or answer for it
    assert k["term"].client.post(f"{API}/device-print/jobs/{job['job_id']}/result",
                                 json={"ok": True}).status_code == 404
    relay.post(f"/device-print/jobs/{job['job_id']}/result", {"ok": False, "message": "Port closed"}, status=204)
    retry = relay.post(f"/device-print/printers/{pid}/next")  # failed: offered again
    assert retry["job_id"] == job["job_id"]
    relay.post(f"/device-print/jobs/{job['job_id']}/result", {"ok": True}, status=204)
    jobs = t.get(f"/kitchen-printers/{pid}/jobs")
    assert jobs[0]["status"] == "done" and jobs[0]["attempts"] == 2 and jobs[0]["result"] == "Sent to printer"

    # Star printers get StarPRNT commands; test pages work too
    t.patch(f"/kitchen-printers/{pid}", {"command_set": "starprnt", "paper_width_mm": 58})
    t.post(f"/kitchen-printers/{pid}/test", status=201)
    data = base64.b64decode(relay.post(f"/device-print/printers/{pid}/next")["data_base64"])
    assert data.startswith(b"\x1b@\x1b\x1dt\x20") and data.endswith(b"\x1bd\x03") and b"TEST PRINT" in data

    # moving it to another terminal: the POS now relays it, the KDS no longer does
    t.patch(f"/kitchen-printers/{pid}", {"relay_device_id": device_id(t, "Till 1")})
    assert relay.get("/device-print/printers") == []
    assert [p["id"] for p in k["term"].client.get(f"{API}/device-print/printers").json()] == [pid]
    t.patch(f"/kitchen-printers/{pid}", {"relay_device_id": None}, 400)


def test_terminal_printer_relay_is_tenant_isolated(kitchen):
    t = kitchen["t"]
    pid = t.post("/kitchen-printers", {"location_id": t.location_id, "name": "USB", "protocol": "terminal",
                                       "relay_device_id": device_id(t, "Line 1")}, 201)["printer"]["id"]
    other = Tenant(new_client())
    other_kds = Screen(other, "kds")
    assert other_kds.get("/device-print/printers") == []
    assert other_kds.client.post(f"{API}/device-print/printers/{pid}/next").status_code == 404
    # nor can another tenant point its printer at this tenant's screen
    other.post("/kitchen-printers", {"location_id": other.location_id, "name": "USB", "protocol": "terminal",
                                     "relay_device_id": device_id(t, "Line 1")}, 400)


def test_escpos_rendering():
    doc = [{"text": "GRILL", "size": "large", "align": "center"}, {"text": "-", "size": "normal", "align": "left"},
           {"text": "Crème brûlée", "size": "normal", "align": "left"}]
    esc = printing.to_escpos(doc, 80)
    assert b"\x1ba\x01\x1d!\x11\x1bE\x01GRILL\n" in esc and b"-" * 48 + b"\n" in esc
    assert "Crème brûlée".encode("cp1252") in esc
    star = printing.to_starprnt(doc, 58)
    assert b"\x1b\x1da\x01\x1bi\x01\x01\x1bEGRILL\n" in star and b"-" * 32 + b"\n" in star


def test_expo_shows_whole_orders_and_hands_them_over(kitchen):
    k, m = kitchen, kitchen["m"]
    first = fire(k["term"], m)  # Grill + Beverage
    second = fire(k["term"], m, coffee(m), rush=True, name="Ana Diaz")
    expo = k["expo"].get("/kds/expo")
    assert [o["order_number"] for o in expo] == [second["order_number"], first["order_number"]]  # rush first
    o = expo[1]
    assert o["fulfillment_status"] == "in_kitchen" and o["customer_name"] == "Lee Chan" and o["server_name"] == "Sam"
    assert sorted(t["station_name"] for t in o["tickets"]) == ["Beverage", "Grill"]
    # one station done: still on expo, its ticket shows done
    grill = next(t for t in o["tickets"] if t["station_name"] == "Grill")
    k["kds"].post(f"/kds/tickets/{grill['id']}/bump")
    o = next(x for x in k["expo"].get("/kds/expo") if x["order_id"] == first["id"])
    assert {t["station_name"]: t["status"] for t in o["tickets"]} == {"Grill": "done", "Beverage": "new"}
    k["expo"].post(f"/kds/orders/{first['id']}/picked-up", status=409)  # not ready yet
    bev = next(t for t in o["tickets"] if t["station_name"] == "Beverage")
    k["kds"].post(f"/kds/tickets/{bev['id']}/bump")
    o = next(x for x in k["expo"].get("/kds/expo") if x["order_id"] == first["id"])
    assert o["fulfillment_status"] == "ready" and o["ready_at"]
    # expo hands it over; it moves to the done list and off the POS ready list
    k["expo"].post(f"/kds/orders/{first['id']}/picked-up", status=204)
    assert first["id"] not in [x["order_id"] for x in k["expo"].get("/kds/expo")]
    assert [x["order_id"] for x in k["expo"].get("/kds/expo?view=done")] == [first["id"]]
    assert k["term"].get(f"/orders/{first['id']}")["fulfillment_status"] == "picked_up"
    # undo a mistaken hand-off
    k["expo"].post(f"/kds/orders/{first['id']}/undo-pickup", status=204)
    assert k["term"].get(f"/orders/{first['id']}")["fulfillment_status"] == "ready"
    k["expo"].post(f"/kds/orders/{first['id']}/undo-pickup", status=409)
    # rush from expo flags every open ticket of the order
    k["expo"].post(f"/kds/orders/{second['id']}/rush", {"priority": False}, status=204)
    assert all(not t["priority"] for t in k["kds"].get("/kds/tickets") if t["order_id"] == second["id"])
    assert k["expo"].get("/kds/expo")[-1]["order_id"] == second["id"]  # no longer first
    # orders with nothing for the kitchen never show
    fire(k["term"], m, {"product_id": m["beer"]["id"]})
    assert len(k["expo"].get("/kds/expo")) == 2


def test_takeout_screen_shows_only_orders_that_leave_and_hands_them_over(kitchen):
    k, m, t = kitchen, kitchen["m"], kitchen["t"]
    takeout = Screen(t, "takeout", "Packing")
    assert takeout.get("/kds/config")["device_role"] == "takeout"
    dine = fire(k["term"], m, channel="dine_in", name=None)
    to_go = fire(k["term"], m, coffee(m), name="Ana Diaz")
    board = takeout.get("/kds/takeout")
    assert [o["order_id"] for o in board["orders"]] == [to_go["id"]]  # dine-in stays on expo only
    o = board["orders"][0]
    assert o["lane"] == "counter" and o["customer_name"] == "Ana Diaz" and o["delivery"] is None
    assert o["balance_due_cents"] == to_go["total_cents"] and board["upcoming"] == []
    assert {x["order_id"] for x in k["expo"].get("/kds/expo")} == {dine["id"], to_go["id"]}
    # the takeout screen may finish a station's part, rush and hand over its own orders, never dine-in ones
    takeout.post(f"/kds/orders/{to_go['id']}/rush", {"priority": True}, status=204)
    takeout.post(f"/kds/orders/{dine['id']}/rush", {"priority": True}, status=404)
    takeout.post(f"/kds/orders/{dine['id']}/picked-up", status=404)
    takeout.post(f"/kds/orders/{to_go['id']}/picked-up", status=409)  # still cooking
    takeout.post(f"/kds/tickets/{o['tickets'][0]['id']}/bump")
    takeout.post(f"/kds/orders/{to_go['id']}/picked-up", status=204)
    assert takeout.get("/kds/takeout")["orders"] == []
    assert [x["order_id"] for x in takeout.get("/kds/takeout?view=done")["orders"]] == [to_go["id"]]
    takeout.post(f"/kds/orders/{to_go['id']}/undo-pickup", status=204)
    assert takeout.get("/kds/takeout")["orders"][0]["fulfillment_status"] == "ready"
    # its own endpoint is kept off the other screens, and it never sees the expo's whole board
    for screen in (k["kds"], k["expo"], k["board"]):
        screen.get("/kds/takeout", status=403)
    takeout.get("/kds/expo", status=403)
    assert takeout.get("/board")["ready"]  # may also show the pickup board


def test_expo_roles_and_isolation(kitchen):
    k, m = kitchen, kitchen["m"]
    order = fire(k["term"], m)
    k["board"].get("/kds/expo", status=403)
    # expo is kept off the line: kitchen displays cannot see whole orders or hand them over
    k["kds"].get("/kds/expo", status=403)
    k["kds"].post(f"/kds/orders/{order['id']}/picked-up", status=403)
    k["kds"].post(f"/kds/orders/{order['id']}/rush", {"priority": True}, status=403)
    # the expo screen can still mark a station's part done, and reads the config as an expo
    assert k["expo"].get("/kds/config")["device_role"] == "expo"
    assert k["kds"].get("/kds/config")["device_role"] == "kds"
    ticket = k["expo"].get("/kds/tickets")[0]
    k["expo"].post(f"/kds/tickets/{ticket['id']}/bump")
    k["board"].post(f"/kds/orders/{order['id']}/picked-up", status=403)
    assert k["term"].client.get(f"{API}/kds/expo").status_code == 403
    other = Tenant(new_client())
    other_expo = Screen(other, "expo")
    assert other_expo.get("/kds/expo") == []
    other_expo.post(f"/kds/orders/{order['id']}/picked-up", status=404)
    other_expo.post(f"/kds/orders/{order['id']}/rush", {"priority": True}, status=404)


DEFAULT_KEYS = {
    "bump": ["Enter", "NumpadEnter"], "next": ["ArrowRight", "Tab"], "prev": ["ArrowLeft", "Shift+Tab"],
    "itemDown": ["ArrowDown"], "itemUp": ["ArrowUp"], "toggleItem": ["Space", "NumpadDecimal"],
    "start": ["KeyS", "Numpad0"], "recall": ["KeyR", "NumpadSubtract"], "rush": ["KeyU", "NumpadMultiply"],
    "reprint": ["KeyP", "NumpadDivide"], "pageDown": ["PageDown", "NumpadAdd"], "pageUp": ["PageUp"],
    "switchView": ["KeyV"], "expo": ["KeyE"], "switchPane": ["KeyX"], "help": ["F1", "Shift+Slash"],
}


def test_shared_bump_bar_layout(kitchen):
    k, t = kitchen, kitchen["t"]
    other_screen = Screen(t, "kds", "Fryer screen")
    assert k["kds"].get("/kds/config")["settings"]["bump_keys"] is None  # built-in default
    layout = {**DEFAULT_KEYS, "bump": ["KeyB"], "help": ["F1"]}
    saved = k["kds"].put("/kds/keys", {"keys": layout})
    assert saved["bump_keys"]["bump"] == ["KeyB"] and saved["bump_keys_updated_by"] == "Line 1"
    # every kitchen screen at the location gets it
    cfg = other_screen.get("/kds/config")["settings"]
    assert cfg["bump_keys"] == layout and cfg["bump_keys_updated_at"]
    # the back office sees it, can replace it, and can go back to the default
    loc = t.location_id
    assert t.get(f"/locations/{loc}/kitchen-settings")["bump_keys_updated_by"] == "Line 1"
    t.put(f"/locations/{loc}/kitchen-keys", {"keys": DEFAULT_KEYS})
    assert other_screen.get("/kds/config")["settings"]["bump_keys_updated_by"] == "Back office"
    t.delete(f"/locations/{loc}/kitchen-keys", status=200)
    assert other_screen.get("/kds/config")["settings"]["bump_keys"] is None
    # saving timers keeps the layout untouched
    k["kds"].put("/kds/keys", {"keys": layout})
    t.put(f"/locations/{loc}/kitchen-settings", {"warn_after_minutes": 6, "late_after_minutes": 10})
    assert other_screen.get("/kds/config")["settings"]["bump_keys"] == layout


def test_shared_bump_bar_layout_is_validated_and_scoped(kitchen):
    k, t = kitchen, kitchen["t"]
    # a layout saved before an action existed (here: no "switchPane") is still accepted
    older = {k2: v for k2, v in DEFAULT_KEYS.items() if k2 != "switchPane"}
    assert k["kds"].put("/kds/keys", {"keys": older})["bump_keys"] == older
    bad = [
        {**DEFAULT_KEYS, "launch": ["KeyL"]},  # an unknown action
        {**DEFAULT_KEYS, "bump": ["Enter"], "next": ["Enter"]},  # one key on two actions
        {**DEFAULT_KEYS, "bump": ["Digit1"]},  # 1-9 jump to tickets
        {**DEFAULT_KEYS, "bump": ["<script>"]},
    ]
    for keys in bad:
        k["kds"].put("/kds/keys", {"keys": keys}, status=422)
    k["board"].put("/kds/keys", {"keys": DEFAULT_KEYS}, status=403)
    assert k["term"].client.put(f"{API}/kds/keys", json={"keys": DEFAULT_KEYS}).status_code == 403
    other = Tenant(new_client())
    other.put(f"/locations/{t.location_id}/kitchen-keys", {"keys": DEFAULT_KEYS}, status=404)
    Screen(other, "kds").put("/kds/keys", {"keys": {**DEFAULT_KEYS, "bump": ["KeyB"]}})
    assert k["kds"].get("/kds/config")["settings"]["bump_keys"] == older  # the other restaurant's layout stays there


def test_cup_labels_print_one_sticker_per_cup(kitchen, client):
    """Cafés: a station with a label printer prints a sticker for each cup it makes, with the number and name to
    call, the drink, size and options."""
    k, m, t = kitchen, kitchen["m"], kitchen["t"]
    label = t.post("/kitchen-printers", {"location_id": t.location_id, "name": "Cup labels",
                                         "protocol": "star_cloudprnt", "paper_width_mm": 58}, 201)
    pid = label["printer"]["id"]
    st = t.patch(f"/kitchen-stations/{k['bev']['id']}", {"label_printer_id": pid})
    assert st["label_printer_id"] == pid and st["printer_id"] is None
    latte = {**coffee(m), "quantity": 2, "notes": "extra hot"}
    order = fire(k["term"], m, latte, burger(m), name="Ana")
    jobs = t.get(f"/kitchen-printers/{pid}/jobs")
    assert [j["kind"] for j in jobs] == ["label", "label"]  # the burger goes to the grill: no label

    auth = basic(label["username"], label["password"])
    c = new_client()
    texts = []
    for _ in jobs:
        r = ok(c.post(f"{API}/print/star", json={"statusCode": "200%20OK"}, headers=auth))
        texts.append(c.get(f"{API}/print/star", params={"token": r["jobToken"]}, headers=auth).text)
        c.delete(f"{API}/print/star", params={"code": "200 OK", "token": r["jobToken"]}, headers=auth)
    assert all(f"#{order['order_number']}  ANA" in x.upper() for x in texts)
    assert all("COFFEE (LARGE)" in x.upper() and "* extra hot" in x for x in texts)
    assert sorted("1 of 2" in x for x in texts) == [False, True] and any("2 of 2" in x for x in texts)
    assert all(max(len(line) for line in x.splitlines()) <= 32 for x in texts)  # 58 mm labels
    # the station's own ticket printer is unaffected, and a label printer of another location is refused
    other = Tenant(client)
    other_pid = other.post("/kitchen-printers", {"location_id": other.location_id, "name": "X",
                                                 "protocol": "star_cloudprnt"}, 201)["printer"]["id"]
    assert t.patch(f"/kitchen-stations/{k['bev']['id']}", {"label_printer_id": other_pid},
                   400)["error"]["code"] == "invalid_printer"
    t.patch(f"/kitchen-stations/{k['bev']['id']}", {"label_printer_id": None})
    fire(k["term"], m, coffee(m))
    assert len(t.get(f"/kitchen-printers/{pid}/jobs")) == 2


def test_meal_deals_bill_one_line_and_send_each_item_to_its_station(kitchen):
    """Cafés: a meal deal is a product whose choices make products. It is billed as one line; the kitchen, cup labels
    and stock see each item, with the options chosen after it."""
    k, m, t = kitchen, kitchen["m"], kitchen["t"]
    rid = t.restaurant_id
    main = t.post("/modifier-groups", {"restaurant_id": rid, "name": "Deal main", "display_name": "Main",
                                       "min_select": 1, "modifiers": [{"name": "Burger",
                                                                       "product_id": m["burger"]["id"]}]}, 201)
    assert main["modifiers"][0]["product_id"] == m["burger"]["id"]
    drink = t.post("/modifier-groups", {"restaurant_id": rid, "name": "Deal drink", "display_name": "Drink",
                                        "min_select": 1, "modifiers": [
                                            {"name": "Small coffee", "product_id": m["coffee"]["id"]},
                                            {"name": "Large coffee", "product_id": m["coffee"]["id"],
                                             "price_delta_cents": 75}]}, 201)
    milk = t.post("/modifier-groups", {"restaurant_id": rid, "name": "Milk", "min_select": 0,
                                       "modifiers": [{"name": "Oat milk", "price_delta_cents": 50}]}, 201)
    deal = t.post("/products", {"restaurant_id": rid, "tax_category_id": t.tax_cats["food"], "name": "Lunch deal",
                                "base_price_cents": 1400,
                                "modifier_group_ids": [main["id"], drink["id"], milk["id"]]}, 201)
    t.patch(f"/categories/{m['mains']['id']}", {"product_ids": [m["burger"]["id"], deal["id"]]})
    # a deal cannot be a choice in a deal, and the product must exist in the restaurant
    nested = t.post("/modifier-groups", {"restaurant_id": rid, "name": "X", "modifiers": [
        {"name": "Deal", "product_id": deal["id"]}]}, 400)
    assert nested["error"]["code"] == "nested_deal"
    assert t.patch(f"/modifier-groups/{milk['id']}", {"modifiers": [{"name": "Ghost", "product_id": str(uuid.uuid4())}]},
                   400)["error"]["code"] == "invalid_product"

    label = t.post("/kitchen-printers", {"location_id": t.location_id, "name": "Labels", "protocol": "star_cloudprnt",
                                         "paper_width_mm": 58}, 201)["printer"]["id"]
    t.patch(f"/kitchen-stations/{k['bev']['id']}", {"label_printer_id": label})
    term = k["term"]
    order = term.post("/orders", {"channel": "takeout", "customer_name": "Bo", "items": [{
        "product_id": deal["id"], "quantity": 1, "modifiers": [
            {"modifier_id": main["modifiers"][0]["id"]}, {"modifier_id": drink["modifiers"][1]["id"]},
            {"modifier_id": milk["modifiers"][0]["id"]}]}]}, status=201)
    [line] = order["items"]
    assert line["name"] == "Lunch deal" and line["line_total_cents"] == 1400 + 75 + 50
    order = term.patch(f"/orders/{order['id']}/items/{line['id']}", {"quantity": 2})
    assert order["subtotal_cents"] == 2 * 1525
    term.post(f"/orders/{order['id']}/send", {"rush": False})
    tickets = {x["station_name"]: x for x in k["kds"].get("/kds/tickets")}
    assert set(tickets) == {"Grill", "Beverage"}
    [b] = tickets["Grill"]["items"]
    assert (b["name"], b["quantity"], b["modifiers"]) == ("Burger", 2, ["(Lunch deal)"])
    [c] = tickets["Beverage"]["items"]
    assert (c["name"], c["quantity"], c["modifiers"]) == ("Large coffee", 2, ["Oat milk", "(Lunch deal)"])
    jobs = t.get(f"/kitchen-printers/{label}/jobs")
    assert [j["kind"] for j in jobs] == ["label", "label"]  # one sticker per coffee, none for the burgers


def test_deal_components_follow_the_choice_order():
    from types import SimpleNamespace as NS

    from app.modules.orders.service import deal_components
    p = uuid.uuid4()
    mods = [NS(name="Extra hot", product_id=None), NS(name="Latte", product_id=p), NS(name="Oat", product_id=None),
            NS(name="Muffin", product_id=p), NS(name="Warmed", product_id=None)]
    out = deal_components("Duo", mods, 3)
    assert [(c["name"], c["modifiers"], c["quantity"]) for c in out] == [
        ("Latte", ["Extra hot", "Oat"], 3), ("Muffin", ["Warmed"], 3)]
    assert deal_components("Plain", [NS(name="Oat", product_id=None)], 1) is None
