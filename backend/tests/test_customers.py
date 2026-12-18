"""Phase 6: customer management and loyalty. Profiles from the POS and the back office, attaching customers to
orders, visit statistics (frequency, average order), notes, addresses, segments, the consent-only marketing export,
the visit-based stamp card (earn, redeem as a discount, give back, refunds), online sign-up claiming a profile,
online rewards, and promo codes at the POS."""
import uuid

import pytest

from app.modules.online import customers as accounts
from app.modules.online import public
from conftest import API, Tenant, new_client, ok

ALL_DAY = {str(d): [["00:00", "24:00"]] for d in range(7)}


def cid() -> str:
    return uuid.uuid4().hex


@pytest.fixture(autouse=True)
def _reset():
    for lim in (public.checkout_limiter, public.register_limiter, accounts.login_limiter):
        lim.reset()


@pytest.fixture
def crm(tenant: Tenant):
    t = tenant
    m = t.simple_menu()
    t.employee("Server", "1234", first_name="Sam")
    t.employee("Manager", "9999", first_name="Mia")
    term = t.terminal()
    term.login("1234")
    return {"t": t, "m": m, "term": term}


def burger(m):
    return {"product_id": m["burger"]["id"], "modifiers": [{"modifier_id": m["doneness"]["modifiers"][0]["id"]}]}


def coffee(m):
    return {"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][0]["id"]}


def paid_order(term, m, customer_id=None, items=None, **extra):
    order = term.post("/orders", {"channel": "takeout", "items": items or [burger(m)]}, 201)
    if customer_id:
        order = term.post(f"/orders/{order['id']}/customer", {"customer_id": customer_id})
    for fn in extra.get("before_pay", []):
        order = fn(order)
    order = term.post(f"/orders/{order['id']}/send")
    r = term.post(f"/orders/{order['id']}/payments", {"client_payment_id": cid(), "method": "cash",
                                                      "amount_cents": order["total_cents"]}, 201)
    return r


def enable_loyalty(t: Tenant, m, **over) -> dict:
    body = {"enabled": True, "name": "Burger card", "stamps_required": 3, "min_spend_cents": 500,
            "reward_type": "free_item", "reward_product_ids": [m["burger"]["id"]], "reward_value": 0,
            "reward_label": "Free burger", "channels": ["pos", "online"], **over}
    return t.put("/loyalty/program", body)


def test_pos_lookup_create_attach_and_stats(crm):
    t, m, term = crm["t"], crm["m"], crm["term"]
    term.post("/pos/customers", {"first_name": "Dana"}, status=400)  # phone or email needed
    dana = term.post("/pos/customers", {"first_name": "Dana", "last_name": "Lee", "phone": "(416) 555-0199",
                                        "marketing_opt_in": True}, 201)
    assert dana["phone"] == "+14165550199" and dana["visit_count"] == 0
    assert [c["id"] for c in term.get("/pos/customers?q=555-0199")] == [dana["id"]]
    assert [c["id"] for c in term.get("/pos/customers?q=dana lee")] == [dana["id"]]
    r = paid_order(term, m, dana["id"])
    assert r["order"]["customer_id"] == dana["id"] and r["order"]["customer_name"] == "Dana Lee"
    paid_order(term, m, dana["id"], items=[burger(m), coffee(m)])
    d = t.get(f"/customers/{dana['id']}")
    assert d["visit_count"] == 2 and d["source"] == "pos" and d["has_account"] is False
    assert d["stats"]["average_order_cents"] == d["total_spent_cents"] // 2
    assert d["marketing_consent_source"] == "pos" and d["marketing_consent_at"]
    hist = t.get(f"/customers/{dana['id']}/orders")
    assert len(hist) == 2 and hist[0]["item_count"] == 2
    # a kitchen employee (no customers.view) cannot look customers up
    t.employee("Kitchen", "5555", first_name="Kim")
    k = t.terminal(name="Kitchen tablet")
    k.login("5555")
    k.get("/pos/customers?q=dana", status=403)


def test_back_office_profiles_notes_addresses_segments_export(crm):
    t, m, term = crm["t"], crm["m"], crm["term"]
    a = t.post("/customers", {"first_name": "Avery", "email": "Avery@Example.com", "phone": "6475550123",
                              "tags": ["VIP", "office"], "dietary_tags": ["vegan"], "birthday": "02-14",
                              "preferences": "Booth by the window", "marketing_opt_in": True}, 201)
    assert a["email"] == "avery@example.com" and a["tags"] == ["vip", "office"]
    t.post("/customers", {"first_name": "Dup", "email": "avery@example.com"}, status=409)
    b = t.post("/customers", {"first_name": "Blake", "email": "blake@example.com"}, 201)
    note = t.post(f"/customers/{a['id']}/notes", {"body": "Allergic to sesame", "pinned": True}, 201)
    assert note["employee_name"] == "Olive Owner"
    t.post(f"/customers/{a['id']}/addresses", {"label": "Office", "line1": "100 Queen St W", "city": "Toronto",
                                               "province": "on", "postal_code": "m5h2n2", "is_default": True}, 201)
    d = t.get(f"/customers/{a['id']}")
    assert d["addresses"][0]["postal_code"] == "M5H2N2" and d["notes"][0]["pinned"]
    # pinned notes and preferences reach the POS
    pos = term.get(f"/pos/customers/{a['id']}")
    assert pos["pinned_notes"] == ["Allergic to sesame"] and pos["dietary_tags"] == ["vegan"]
    paid_order(term, m, a["id"])
    segs = {s["key"]: s["count"] for s in t.get("/customers/segments")}
    assert segs["all"] == 2 and segs["never"] == 1 and segs["marketing"] == 1 and segs["new"] == 2
    assert t.get("/customers?segment=never")["items"][0]["id"] == b["id"]
    assert t.get("/customers?tag=vip")["total"] == 1
    assert t.get("/customers?q=avery")["items"][0]["visit_count"] == 1
    # withdrawing consent is recorded; the export only ever contains consented customers
    r = t.client.get(f"{API}/customers/export.csv", headers=t.h)
    assert r.status_code == 200 and "avery@example.com" in r.text and "blake@example.com" not in r.text
    body = {k: d[k] for k in ("first_name", "last_name", "email", "phone", "birthday", "tags", "dietary_tags",
                              "preferences", "is_active")}
    d = t.patch(f"/customers/{a['id']}", {**body, "marketing_opt_in": False})
    assert d["marketing_opt_in"] is False and d["marketing_consent_source"] == "withdrawn:admin"
    assert "avery@example.com" not in t.client.get(f"{API}/customers/export.csv", headers=t.h).text


def test_stamp_card_earn_redeem_release_and_refund(crm):
    t, m, term = crm["t"], crm["m"], crm["term"]
    t.put("/loyalty/program", {"enabled": True, "reward_type": "free_item", "reward_product_ids": []}, status=400)
    enable_loyalty(t, m)
    c = term.post("/pos/customers", {"first_name": "Robin", "phone": "4165550111"}, 201)
    paid_order(term, m, c["id"], items=[coffee(m)])  # $2.50 < $5 minimum: no stamp
    for _ in range(3):
        paid_order(term, m, c["id"])
    card = term.get(f"/pos/customers/{c['id']}")["loyalty"]
    assert (card["stamps"], card["rewards_available"], card["lifetime_stamps"]) == (0, 1, 3)
    # redeem on an order without a burger: refused
    order = term.post("/orders", {"channel": "takeout", "items": [coffee(m)]}, 201)
    term.post(f"/orders/{order['id']}/customer", {"customer_id": c["id"]})
    err = term.post(f"/orders/{order['id']}/loyalty/redeem", status=400)
    assert err["error"]["code"] == "no_reward_item"
    term.post(f"/orders/{order['id']}/items", {"items": [burger(m)]})
    o = term.post(f"/orders/{order['id']}/loyalty/redeem")
    assert o["loyalty_reward"] and o["discount_cents"] == 1250 and o["discount_reason"] == "Free burger"
    assert term.get(f"/pos/customers/{c['id']}")["loyalty"]["rewards_available"] == 0
    term.post(f"/orders/{order['id']}/loyalty/redeem", status=409)
    # removing the reward gives it back (no manager needed)
    o = term.post(f"/orders/{order['id']}/discount/remove", {})
    assert not o["loyalty_reward"] and o["discount_cents"] == 0
    assert term.get(f"/pos/customers/{c['id']}")["loyalty"]["rewards_available"] == 1
    o = term.post(f"/orders/{order['id']}/loyalty/redeem")
    o = term.post(f"/orders/{order['id']}/send")
    r = term.post(f"/orders/{order['id']}/payments", {"client_payment_id": cid(), "method": "cash",
                                                      "amount_cents": o["total_cents"]}, 201)
    assert r["order"]["payment_status"] == "paid"
    card = term.get(f"/pos/customers/{c['id']}")["loyalty"]
    assert (card["stamps"], card["rewards_available"], card["rewards_redeemed"]) == (0, 0, 1)  # $2.50 net: no stamp
    # a fully refunded visit loses its stamp
    r = paid_order(term, m, c["id"])
    assert term.get(f"/pos/customers/{c['id']}")["loyalty"]["stamps"] == 1
    p = r["payment"]
    term.post(f"/payments/{p['id']}/refunds", {"client_refund_id": cid(), "amount_cents": p["amount_cents"],
                                               "reason": "Wrong order", "approval": {"pin": "9999"}}, 201)
    assert term.get(f"/pos/customers/{c['id']}")["loyalty"]["stamps"] == 0
    hist = [e["kind"] for e in t.get(f"/customers/{c['id']}/loyalty")]
    assert hist.count("earn") == 4 and hist.count("redeem") == 2 and "release" in hist and "reverse" in hist
    # manager adjustment
    adj = t.post(f"/customers/{c['id']}/loyalty/adjust", {"stamps": 2, "note": "Paper card brought in"})
    assert adj["stamps"] == 2


def test_voiding_an_order_gives_the_reward_back(crm):
    t, m, term = crm["t"], crm["m"], crm["term"]
    enable_loyalty(t, m, stamps_required=2, reward_type="amount", reward_value=500, reward_product_ids=[],
                   reward_label="$5 off")
    c = term.post("/pos/customers", {"first_name": "Jo", "email": "jo@example.com"}, 201)
    paid_order(term, m, c["id"])
    paid_order(term, m, c["id"])
    order = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, 201)
    term.post(f"/orders/{order['id']}/customer", {"customer_id": c["id"]})
    o = term.post(f"/orders/{order['id']}/loyalty/redeem")
    assert o["discount_cents"] == 500
    term.post(f"/orders/{order['id']}/customer", {"customer_id": None}, status=409)  # reward attached
    term.post(f"/orders/{order['id']}/void", {"reason": "Left", "approval": {"pin": "9999"}})
    assert term.get(f"/pos/customers/{c['id']}")["loyalty"]["rewards_available"] == 1


def test_online_signup_claims_profile_and_uses_reward(crm):
    t, m, term = crm["t"], crm["m"], crm["term"]
    enable_loyalty(t, m, stamps_required=2)
    t.patch(f"/locations/{t.location_id}", {"address_line1": "1 King St W", "postal_code": "M5H 1A1",
                                            "phone": "416-555-0100"})
    sf = t.get(f"/locations/{t.location_id}/storefront")
    body = {k: sf[k] for k in sf if k not in ("location_id", "public_url", "online_payments_ready",
                                               "email_configured", "sms_configured", "updated_at")}
    t.put(f"/locations/{t.location_id}/storefront", {**body, "enabled": True, "hours": ALL_DAY,
                                                     "accept_mode": "manual"})
    c = term.post("/pos/customers", {"first_name": "Casey", "email": "casey@example.com"}, 201)
    paid_order(term, m, c["id"])
    paid_order(term, m, c["id"])
    web = new_client()
    slug = sf["slug"]
    reg = ok(web.post(f"{API}/public/stores/{slug}/account/register", json={
        "email": "Casey@example.com", "password": "long-enough-pw", "first_name": "Casey",
        "marketing_opt_in": True}), 201)
    assert reg["customer"]["id"] == c["id"]  # the profile became the account
    ok(web.post(f"{API}/public/stores/{slug}/account/register", json={
        "email": "casey@example.com", "password": "long-enough-pw", "first_name": "C"}), 409)
    h = {"Authorization": f"Bearer {reg['access_token']}"}
    # earlier POS orders are not shown in the online history
    assert ok(web.get(f"{API}/public/stores/{slug}/account/orders", headers=h)) == []
    q = ok(web.post(f"{API}/public/stores/{slug}/quote", json={"items": [burger(m)], "use_reward": True},
                    headers=h))
    assert q["reward_applied"] and q["discount_cents"] == 1250 and q["loyalty"]["rewards_available"] == 1
    anon = ok(new_client().post(f"{API}/public/stores/{slug}/quote", json={"items": [burger(m)], "use_reward": True}))
    assert anon["reward_error"] == "Sign in to use your rewards" and anon["discount_cents"] == 0
    out = ok(web.post(f"{API}/public/stores/{slug}/checkout", headers=h, json={
        "items": [burger(m), coffee(m)], "use_reward": True, "client_order_id": cid(), "payment": "in_store",
        "contact": {"name": "Casey", "email": "casey@example.com"}}), 201)
    assert out["order"]["discount_cents"] == 1250
    d = t.get(f"/customers/{c['id']}")
    assert d["has_account"] and d["loyalty"]["rewards_available"] == 0 and d["marketing_consent_source"] == \
        "online_signup"


def test_promo_code_at_the_pos(crm):
    t, m, term = crm["t"], crm["m"], crm["term"]
    t.post("/promo-codes", {"code": "WELCOME10", "discount_type": "percent", "value": "10",
                            "channels": ["pickup"]}, 201)
    t.post("/promo-codes", {"code": "COUNTER5", "discount_type": "amount", "value": "500", "channels": ["pos"],
                            "max_redemptions": 1}, 201)
    order = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, 201)
    err = term.post(f"/orders/{order['id']}/promo", {"code": "welcome10"}, status=400)
    assert err["error"]["code"] == "promo_invalid"
    o = term.post(f"/orders/{order['id']}/promo", {"code": "counter5"})
    assert o["discount_cents"] == 500 and o["promo_code_id"]
    other = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, 201)
    term.post(f"/orders/{other['id']}/promo", {"code": "COUNTER5"}, status=400)  # fully used
    term.post(f"/orders/{order['id']}/discount/remove", {})  # gives the code back
    assert term.post(f"/orders/{other['id']}/promo", {"code": "COUNTER5"})["discount_cents"] == 500
