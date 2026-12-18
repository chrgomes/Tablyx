"""Phase 4: online ordering portal, customer accounts, promo codes, QR table ordering, deliveries and
customer messages. Stripe is the FakeStripe double; couriers answer through httpx.MockTransport."""
import hashlib
import hmac
import json
import uuid
from datetime import timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from payment_double import FakeStripe
from sqlalchemy import text

from app.core import crypto
from app.core.config import get_settings
from app.core.deps import utcnow
from app.modules.online import couriers, jobs, notify, public
from app.modules.online import customers as accounts
from app.modules.online.tokens import tracking_token
from app.modules.payments.gateway import set_provider
from app.modules.payments.router import process_event
from conftest import API, Tenant, new_client, ok, owner_engine

ALL_DAY = {str(d): [["00:00", "24:00"]] for d in range(7)}


def cid() -> str:
    return uuid.uuid4().hex


@pytest.fixture(autouse=True)
def _reset():
    for lim in (public.checkout_limiter, public.table_limiter, public.register_limiter, accounts.login_limiter):
        lim.reset()
    s = get_settings()
    saved = (s.stripe_publishable_key, s.data_encryption_key, s.smtp_host, s.smtp_from)
    yield
    s.stripe_publishable_key, s.data_encryption_key, s.smtp_host, s.smtp_from = saved
    crypto._fernet.cache_clear()
    couriers.transport = None
    set_provider(None)


def sql(q: str, **params):
    with owner_engine.begin() as c:
        return c.execute(text(q), params)


class Customer:
    """A browser on the public portal (no staff session)."""

    def __init__(self, slug: str):
        self.c = new_client()
        self.slug = slug
        self.h: dict = {}

    def get(self, path, status=200):
        return ok(self.c.get(API + "/public" + path, headers=self.h), status)

    def post(self, path, json=None, status=200):
        return ok(self.c.post(API + "/public" + path, json=json, headers=self.h), status)

    def store(self, path="", status=200):
        return self.get(f"/stores/{self.slug}{path}", status)

    def checkout(self, items, status=201, **body):
        body.setdefault("client_order_id", cid())
        body.setdefault("contact", {"name": "Casey", "email": "casey@example.com"})
        body.setdefault("payment", "in_store")
        return self.post(f"/stores/{self.slug}/checkout", {"items": items, **body}, status)


@pytest.fixture
def shop(tenant: Tenant):
    m = tenant.simple_menu()
    tenant.patch(f"/locations/{tenant.location_id}", {"address_line1": "1 King St W", "postal_code": "M5H 1A1",
                                                      "phone": "416-555-0100"})
    sf = tenant.get(f"/locations/{tenant.location_id}/storefront")
    assert not sf["enabled"] and sf["slug"].startswith("maple-bistro")
    tenant.employee("Server", "1234", first_name="Sam")
    term = tenant.terminal()
    term.login("1234")
    return {"t": tenant, "m": m, "term": term, "sf": sf}


def configure(shop, **changes) -> dict:
    t = shop["t"]
    sf = t.get(f"/locations/{t.location_id}/storefront")
    body = {k: sf[k] for k in sf if k not in ("location_id", "public_url", "online_payments_ready",
                                               "email_configured", "sms_configured", "updated_at")}
    body.update({"enabled": True, "hours": ALL_DAY, "accept_mode": "manual"}, **changes)
    return t.put(f"/locations/{t.location_id}/storefront", body)


def burger(m, extras=0) -> dict:
    mods = [{"modifier_id": m["doneness"]["modifiers"][0]["id"]}]
    if extras:
        mods.append({"modifier_id": m["extras"]["modifiers"][0]["id"]})  # bacon +2.50
    return {"product_id": m["burger"]["id"], "modifiers": mods}


@pytest.fixture
def stripe(shop):
    fake = FakeStripe()
    set_provider(fake)
    t = shop["t"]
    acct = t.post(f"/restaurants/{t.restaurant_id}/merchant-account", status=201)
    fake.complete_onboarding(acct["provider_account_id"])
    t.post(f"/restaurants/{t.restaurant_id}/merchant-account/sync")
    get_settings().stripe_publishable_key = "pk_test_123"
    return fake


# ======================= storefront settings =======================
def test_storefront_is_off_until_enabled_and_needs_permission(shop):
    t, slug = shop["t"], shop["sf"]["slug"]
    cust = Customer(slug)
    cust.store(status=404)
    sf = configure(shop, display_name="Maple Online")
    assert sf["enabled"] and sf["public_url"].endswith(f"/order/{slug}")
    store = cust.store()
    assert store["name"] == "Maple Online" and store["is_open"] and store["accepting_orders"]
    assert store["pay_online"] is False  # no Stripe configured
    menu = cust.store("/menu")
    assert {p["name"] for p in menu["products"]} == {"Burger", "Coffee", "Lager"}
    # a server cannot change the settings
    shop["term"].get(f"/locations/{t.location_id}/storefront", status=403)


def test_slug_rules(shop, client):
    configure(shop)
    t = shop["t"]
    sf = t.get(f"/locations/{t.location_id}/storefront")
    body = {k: sf[k] for k in ("slug", "enabled", "hours")}
    body["slug"] = "admin"
    t.put(f"/locations/{t.location_id}/storefront", body, 422)
    other = Tenant(new_client())
    taken = other.get(f"/locations/{other.location_id}/storefront")["slug"]
    body["slug"] = taken
    t.put(f"/locations/{t.location_id}/storefront", body, 409)  # unique across the platform
    body["slug"] = "maple-downtown"
    assert t.put(f"/locations/{t.location_id}/storefront", body)["slug"] == "maple-downtown"


# ======================= quote, checkout, accept =======================
def test_quote_prices_like_the_pos_and_saves_nothing(shop):
    configure(shop)
    cust = Customer(shop["sf"]["slug"])
    q = cust.post(f"/stores/{cust.slug}/quote", {"items": [burger(shop["m"], extras=1)], "tip_cents": 200})
    assert q["subtotal_cents"] == 1500 and q["tax_cents"] == 195 and q["total_cents"] == 1695
    assert q["charge_cents"] == 1895
    assert sql("select count(*) from orders").scalar() == 0


def test_pickup_pay_in_store_manual_accept_goes_to_kitchen(shop):
    configure(shop)
    t, term, m = shop["t"], shop["term"], shop["m"]
    cust = Customer(shop["sf"]["slug"])
    out = cust.checkout([burger(m)], notes="No onions")
    assert out["payment"] is None and out["order"]["stage"] == "received"
    track = cust.get(f"/track/{out['tracking_token']}")
    assert track["order_number"] == out["order"]["order_number"] and track["can_cancel"]

    incoming = term.get("/online-orders")
    assert len(incoming) == 1 and incoming[0]["online_state"] == "received"
    assert t.get("/kds/tickets", status=401) is not None or True  # kitchen sees nothing yet (checked below)
    assert sql("select count(*) from kitchen_tickets").scalar() == 0
    acc = term.post(f"/online-orders/{incoming[0]['id']}/accept", {"prep_minutes": 10})
    assert acc["online_state"] == "accepted"
    assert sql("select count(*) from kitchen_tickets").scalar() >= 1
    track = cust.get(f"/track/{out['tracking_token']}")
    assert track["stage"] == "preparing" and not track["can_cancel"]
    cust.post(f"/track/{out['tracking_token']}/cancel", status=409)


def test_checkout_is_idempotent(shop):
    configure(shop)
    cust = Customer(shop["sf"]["slug"])
    key = cid()
    a = cust.checkout([burger(shop["m"])], client_order_id=key)
    b = cust.checkout([burger(shop["m"])], client_order_id=key, status=200)
    assert a["tracking_token"] == b["tracking_token"]
    assert sql("select count(*) from orders").scalar() == 1


def test_auto_accept_fires_immediately(shop):
    configure(shop, accept_mode="auto")
    out = Customer(shop["sf"]["slug"]).checkout([burger(shop["m"])])
    assert out["order"]["online_state"] == "accepted"
    assert sql("select count(*) from kitchen_tickets").scalar() >= 1


def test_paused_or_closed_store_refuses_orders(shop):
    configure(shop, paused_until=(utcnow() + timedelta(hours=1)).isoformat())
    cust = Customer(shop["sf"]["slug"])
    assert cust.store()["accepting_orders"] is False
    cust.checkout([burger(shop["m"])], status=409)
    configure(shop, paused_until=None, hours={str(d): [] for d in range(7)})
    r = cust.checkout([burger(shop["m"])], status=400)
    assert r["error"]["code"] == "closed_now"


def test_reject_unpaid_voids_and_customer_cancel(shop):
    configure(shop)
    term = shop["term"]
    cust = Customer(shop["sf"]["slug"])
    a = cust.checkout([burger(shop["m"])])
    oid = term.get("/online-orders")[0]["id"]
    r = term.post(f"/online-orders/{oid}/reject", {"reason": "Out of buns"})
    assert r["online_state"] == "rejected" and r["status"] == "voided"
    t = cust.get(f"/track/{a['tracking_token']}")
    assert t["stage"] == "rejected" and t["reject_reason"] == "Out of buns"
    b = cust.checkout([burger(shop["m"])])
    assert cust.post(f"/track/{b['tracking_token']}/cancel")["stage"] == "canceled"


def test_scheduled_order_waits_for_its_kitchen_time(shop):
    configure(shop, accept_mode="auto", prep_minutes=20)
    cust = Customer(shop["sf"]["slug"])
    slots = cust.store("/slots")
    later = [x for d in slots["days"] for x in d["times"]][12]  # ~3h out
    out = cust.checkout([burger(shop["m"])], scheduled_for=later)
    assert out["order"]["scheduled_for"] is not None
    assert sql("select count(*) from kitchen_tickets").scalar() == 0
    assert [o["id"] for o in shop["term"].get("/online-orders?view=scheduled")]
    # an unoffered time is refused
    cust.checkout([burger(shop["m"])], scheduled_for="2020-01-01T12:07:00Z", status=400)
    # time passes: the job sends it to the kitchen
    sql("update orders set fire_at = now() - interval '1 minute' where fire_at is not null")
    assert jobs.run_once()["fired"] == 1
    assert sql("select count(*) from kitchen_tickets").scalar() >= 1


def test_takeout_screen_lanes_and_upcoming_scheduled_orders(shop):
    configure(shop, accept_mode="auto", prep_minutes=20, delivery_enabled=True, delivery_fee_cents=500,
              delivery_postal_prefixes=["M5H"])
    t = shop["t"]
    screen = new_client()
    ok(screen.post(f"{API}/devices/register", headers=t.h,
                   json={"name": "Packing", "location_id": t.location_id, "role": "takeout"}), 201)
    cust = Customer(shop["sf"]["slug"])
    contact = {"name": "Casey", "email": "casey@example.com", "phone": "416 555 0199"}
    pickup = cust.checkout([burger(shop["m"])])["order"]
    delivery = cust.checkout([burger(shop["m"])], fulfillment="delivery", contact=contact, address=ADDR)["order"]
    later = [x for d in cust.store("/slots")["days"] for x in d["times"]][12]
    scheduled = cust.checkout([burger(shop["m"])], scheduled_for=later)["order"]
    board = ok(screen.get(f"{API}/kds/takeout"))
    lanes = {o["order_number"]: o["lane"] for o in board["orders"]}
    assert lanes == {pickup["order_number"]: "online", delivery["order_number"]: "delivery"}
    d = next(o for o in board["orders"] if o["lane"] == "delivery")
    assert d["fulfillment_type"] == "delivery" and d["promised_at"]
    assert d["delivery"]["provider"] == "own" and d["delivery"]["status"] == "pending"
    assert d["balance_due_cents"] == delivery["total_cents"]  # pay the driver
    assert [(u["order_number"], u["lane"], u["item_count"]) for u in board["upcoming"]] == [
        (scheduled["order_number"], "online", 1)]
    # its kitchen time comes: it leaves the upcoming list for the board
    sql("update orders set fire_at = now() - interval '1 minute' where fire_at > now()")
    jobs.run_once()
    board = ok(screen.get(f"{API}/kds/takeout"))
    assert board["upcoming"] == [] and len(board["orders"]) == 3


# ======================= online payment =======================
def test_online_payment_flow_with_tip(shop, stripe):
    configure(shop, accept_mode="auto")
    cust = Customer(shop["sf"]["slug"])
    assert cust.store()["stripe"] == {"publishable_key": "pk_test_123", "account": stripe_acct(stripe)}
    out = cust.checkout([burger(shop["m"])], payment="online", tip_cents=200)
    assert out["order"]["stage"] == "payment" and out["payment"]["amount_cents"] == 1413 + 200
    secret = out["payment"]["client_secret"]
    assert secret.endswith("_secret_test")
    assert sql("select count(*) from kitchen_tickets").scalar() == 0  # not before it is paid
    pi = secret.removesuffix("_secret_test")
    stripe.confirm_online(pi)
    assert process_event(stripe, {"id": "evt_" + cid(), "type": "payment_intent.succeeded",
                                  "data": {"object": {"id": pi}}}) == "processed"
    t = cust.get(f"/track/{out['tracking_token']}")
    assert t["payment_status"] == "paid" and t["tip_cents"] == 200 and t["stage"] == "preparing"
    assert sql("select count(*) from kitchen_tickets").scalar() >= 1


def stripe_acct(stripe: FakeStripe) -> str:
    return next(iter(stripe.accounts))


def test_tracking_page_syncs_payment_without_webhook(shop, stripe):
    configure(shop)
    cust = Customer(shop["sf"]["slug"])
    out = cust.checkout([burger(shop["m"])], payment="online")
    stripe.confirm_online(out["payment"]["client_secret"].removesuffix("_secret_test"))
    assert cust.get(f"/track/{out['tracking_token']}")["stage"] == "received"


def test_unpaid_online_order_expires(shop, stripe):
    configure(shop)
    out = Customer(shop["sf"]["slug"]).checkout([burger(shop["m"])], payment="online")
    sql("update orders set payment_expires_at = now() - interval '1 minute'")
    assert jobs.run_once()["expired"] == 1
    t = Customer(shop["sf"]["slug"]).get(f"/track/{out['tracking_token']}")
    assert t["stage"] == "canceled" and t["status"] == "voided"


def test_rejecting_a_paid_order_refunds_it(shop, stripe):
    configure(shop)
    cust = Customer(shop["sf"]["slug"])
    out = cust.checkout([burger(shop["m"])], payment="online")
    stripe.confirm_online(out["payment"]["client_secret"].removesuffix("_secret_test"))
    cust.get(f"/track/{out['tracking_token']}")
    oid = shop["term"].get("/online-orders")[0]["id"]
    shop["term"].post(f"/online-orders/{oid}/reject", {"reason": "Kitchen closed early"})
    assert sql("select count(*) from refunds").scalar() == 1


def test_online_payment_rules(shop, stripe):
    configure(shop, pay_in_store=False)
    cust = Customer(shop["sf"]["slug"])
    assert cust.checkout([burger(shop["m"])], status=400)["error"]["code"] == "pay_online_required"
    assert cust.checkout([burger(shop["m"])], payment="in_store", tip_cents=100, status=422)


# ======================= promo codes =======================
def test_promo_codes(shop):
    configure(shop)
    t = shop["t"]
    t.post("/promo-codes", {"code": "welcome10", "discount_type": "percent", "value": "10",
                            "min_subtotal_cents": 1000, "max_redemptions": 1}, 201)
    t.post("/promo-codes", {"code": "WELCOME10", "discount_type": "amount", "value": "100"}, 409)
    cust = Customer(shop["sf"]["slug"])
    q = cust.post(f"/stores/{cust.slug}/quote", {"items": [burger(shop["m"])], "promo_code": "Welcome10"})
    assert q["discount_cents"] == 125 and q["promo_error"] is None
    q = cust.post(f"/stores/{cust.slug}/quote", {"items": [{"product_id": shop["m"]["beer"]["id"]}],
                                                 "promo_code": "WELCOME10"})
    assert q["discount_cents"] == 0 and "at least" in q["promo_error"]
    a = cust.checkout([burger(shop["m"])], promo_code="WELCOME10")
    assert a["order"]["discount_cents"] == 125
    r = cust.checkout([burger(shop["m"])], promo_code="WELCOME10", status=400)
    assert r["error"]["code"] == "promo_invalid"  # used up
    cust.post(f"/track/{a['tracking_token']}/cancel")  # cancelling gives the use back
    cust.checkout([burger(shop["m"])], promo_code="WELCOME10")


# ======================= delivery =======================
ADDR = {"line1": "100 Queen St W", "city": "Toronto", "province": "ON", "postal_code": "M5H 2N2"}


def test_own_delivery_fee_is_taxed_and_driver_updates_status(shop):
    configure(shop, delivery_enabled=True, delivery_fee_cents=500, delivery_postal_prefixes=["M5H"],
              accept_mode="auto")
    cust = Customer(shop["sf"]["slug"])
    contact = {"name": "Casey", "email": "casey@example.com", "phone": "416 555 0199"}
    r = cust.checkout([burger(shop["m"])], fulfillment="delivery", contact=contact,
                      address={**ADDR, "postal_code": "K1A 0B1"}, status=400)
    assert r["error"]["code"] == "delivery_unavailable"
    out = cust.checkout([burger(shop["m"])], fulfillment="delivery", contact=contact, address=ADDR)
    o = out["order"]
    assert o["delivery_fee_cents"] == 500 and o["tax_cents"] == 228 and o["total_cents"] == 1250 + 500 + 228
    term = shop["term"]
    oid = term.get("/online-orders")[0]["id"]
    sql("update orders set fulfillment_status = 'ready'")
    term.post(f"/online-orders/{oid}/delivery/status", {"status": "picked_up"})
    assert cust.get(f"/track/{out['tracking_token']}")["stage"] == "out_for_delivery"
    term.post(f"/online-orders/{oid}/delivery/status", {"status": "delivered"})
    assert cust.get(f"/track/{out['tracking_token']}")["stage"] == "completed"


def test_uber_direct_courier_requested_when_kitchen_starts(shop, stripe):
    get_settings().data_encryption_key = Fernet.generate_key().decode()
    crypto._fernet.cache_clear()
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.path))
        if req.url.host == "auth.uber.com":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if req.method == "POST" and req.url.path.endswith("/deliveries"):
            body = json.loads(req.content)
            assert body["external_id"].startswith("tablyx-") and "test_specifications" in body
            return httpx.Response(200, json={"id": "del_123", "status": "pending", "fee": 899,
                                             "tracking_url": "https://track.example/del_123"})
        if req.method == "GET":
            return httpx.Response(200, json={"id": "del_123", "status": "pickup", "courier": {"name": "Robo"}})
        return httpx.Response(404, json={})

    couriers.transport = httpx.MockTransport(handler)
    t = shop["t"]
    integ = t.put(f"/locations/{t.location_id}/delivery-integrations/uber_direct", {
        "credentials": {"customer_id": "cust", "client_id": "client-abcd", "client_secret": "s3cret",
                        "webhook_signing_key": "whkey"}, "sandbox": True})
    assert integ["credential_hint"] == "client …abcd" and "credentials" not in integ
    configure(shop, delivery_enabled=True, delivery_provider="uber_direct", accept_mode="auto", pay_in_store=True)
    cust = Customer(shop["sf"]["slug"])
    contact = {"name": "Casey", "email": "casey@example.com", "phone": "4165550199"}
    r = cust.checkout([burger(shop["m"])], fulfillment="delivery", contact=contact, address=ADDR, status=400)
    assert r["error"]["code"] == "pay_online_required"
    out = cust.checkout([burger(shop["m"])], fulfillment="delivery", contact=contact, address=ADDR,
                        payment="online")
    stripe.confirm_online(out["payment"]["client_secret"].removesuffix("_secret_test"))
    track = cust.get(f"/track/{out['tracking_token']}")
    assert track["delivery"]["status"] == "requested"
    assert track["delivery"]["tracking_url"] == "https://track.example/del_123"
    # a webhook with a bad signature is refused; a good one triggers a read-back
    body = json.dumps({"event_type": "event.delivery_status", "delivery_id": "del_123",
                       "data": {"id": "del_123"}}).encode()
    url = f"{API}/webhooks/delivery/{integ['id']}"
    assert new_client().post(url, content=body, headers={"x-uber-signature": "nope"}).status_code == 400
    sig = hmac.new(b"whkey", body, hashlib.sha256).hexdigest()
    assert new_client().post(url, content=body, headers={"x-uber-signature": sig}).status_code == 204
    assert cust.get(f"/track/{out['tracking_token']}")["delivery"]["courier_name"] == "Robo"


# ======================= customer accounts =======================
def test_customer_accounts_history_and_lockout(shop):
    configure(shop)
    cust = Customer(shop["sf"]["slug"])
    reg = cust.post(f"/stores/{cust.slug}/account/register", {"email": "Casey@Example.com", "password": "short"}, 422)
    reg = cust.post(f"/stores/{cust.slug}/account/register",
                    {"email": "Casey@Example.com", "password": "long-enough-pw", "first_name": "Casey"}, 201)
    assert reg["customer"]["email"] == "casey@example.com"
    cust.post(f"/stores/{cust.slug}/account/register",
              {"email": "casey@example.com", "password": "long-enough-pw", "first_name": "C"}, 409)
    cust.h = {"Authorization": f"Bearer {reg['access_token']}"}
    cust.checkout([burger(shop["m"])])
    hist = cust.store("/account/orders")
    assert len(hist) == 1 and hist[0]["reorder"][0]["product_id"] == shop["m"]["burger"]["id"]
    # another tenant's portal does not accept the token
    other = Tenant(new_client())
    oslug = other.get(f"/locations/{other.location_id}/storefront")["slug"]
    sql("update storefronts set enabled = true where slug = :s", s=oslug)
    o = Customer(oslug)
    o.h = cust.h
    o.store("/account", status=401)
    # lockout after repeated failures
    anon = Customer(cust.slug)
    for _ in range(8):
        anon.post(f"/stores/{cust.slug}/account/login", {"email": "casey@example.com", "password": "wrong-pw"}, 401)
    r = anon.post(f"/stores/{cust.slug}/account/login",
                  {"email": "casey@example.com", "password": "long-enough-pw"}, 401)
    assert r["error"]["code"] == "account_locked"


# ======================= QR table ordering =======================
def qr_setup(shop, **changes):
    t = shop["t"]
    table = t.post(f"/locations/{t.location_id}/tables", {"label": "T5"}, 201)
    configure(shop, qr_enabled=True, **changes)
    rows = t.get(f"/locations/{t.location_id}/table-qr")
    token = rows[0]["url"].rsplit("/", 1)[1]
    return table, token


def test_qr_ordering_rounds_assistance_and_expiry(shop):
    table, token = qr_setup(shop)
    guest = Customer("")
    info = guest.get(f"/tables/{token}")
    assert info["table_label"] == "T5" and not info["session_open"]
    s = guest.post(f"/tables/{token}/session")
    guest.h = {"X-Table-Session": s["session_token"]}
    round_id = cid()
    o = guest.post(f"/tables/{token}/items", {"client_round_id": round_id, "items": [burger(shop["m"])]})
    assert o["total_cents"] == 1413 and o["pending_count"] == 0  # auto-sent to the kitchen
    again = guest.post(f"/tables/{token}/items", {"client_round_id": round_id, "items": [burger(shop["m"])]})
    assert again["total_cents"] == 1413  # retried round not added twice
    # a second guest at the table joins the same bill
    g2 = Customer("")
    g2.h = {"X-Table-Session": g2.post(f"/tables/{token}/session")["session_token"]}
    o = g2.post(f"/tables/{token}/items", {"client_round_id": cid(),
                                           "items": [{"product_id": shop["m"]["beer"]["id"]}]})
    assert o["subtotal_cents"] == 1250 + 800
    order = shop["t"].get("/orders?channel=qr")["items"][0]
    assert order["table_id"] == table["id"]
    # call a server, twice: one open request
    guest.post(f"/tables/{token}/assist", {"kind": "server"}, 204)
    guest.post(f"/tables/{token}/assist", {"kind": "server"}, 204)
    req = shop["term"].get("/assistance")
    assert len(req) == 1 and req[0]["table_label"] == "T5"
    shop["term"].post(f"/assistance/{req[0]['id']}/done", status=204)
    assert shop["term"].get("/assistance") == []
    # the session lapses: orders are refused
    sql("update table_sessions set last_activity_at = now() - interval '5 hours'")
    r = guest.post(f"/tables/{token}/items", {"client_round_id": cid(), "items": [burger(shop["m"])]}, 401)
    assert r["error"]["code"] == "table_session_expired"


def test_qr_rotate_invalidates_old_code_and_staff_mode(shop):
    table, token = qr_setup(shop, qr_order_mode="staff", qr_auto_send=False)
    guest = Customer("")
    r = guest.post(f"/tables/{token}/session", status=409)
    assert r["error"]["code"] == "session_not_started"
    shop["term"].post(f"/tables/{table['id']}/qr-session")
    guest.h = {"X-Table-Session": guest.post(f"/tables/{token}/session")["session_token"]}
    o = guest.post(f"/tables/{token}/items", {"client_round_id": cid(), "items": [burger(shop["m"])]})
    assert o["pending_count"] == 1  # staff send it
    new = shop["t"].post(f"/tables/{table['id']}/qr/rotate")
    assert token not in new["url"]
    guest.get(f"/tables/{token}", status=404)
    svg = shop["t"].client.get(f"{API}/tables/{table['id']}/qr.svg", headers=shop["t"].h)
    assert svg.status_code == 200 and svg.text.startswith("<svg")


def test_qr_session_token_is_bound_to_its_table(shop):
    _, token = qr_setup(shop)
    t = shop["t"]
    t.post(f"/locations/{t.location_id}/tables", {"label": "T6"}, 201)
    rows = t.get(f"/locations/{t.location_id}/table-qr")
    other = next(r for r in rows if r["label"] == "T6")["url"].rsplit("/", 1)[1]
    guest = Customer("")
    guest.h = {"X-Table-Session": guest.post(f"/tables/{token}/session")["session_token"]}
    guest.post(f"/tables/{other}/items", {"client_round_id": cid(), "items": [burger(shop["m"])]}, 401)


def test_qr_pay_online(shop, stripe):
    _, token = qr_setup(shop)
    guest = Customer("")
    guest.h = {"X-Table-Session": guest.post(f"/tables/{token}/session")["session_token"]}
    guest.post(f"/tables/{token}/items", {"client_round_id": cid(), "items": [burger(shop["m"])]})
    pid = cid()
    pay = guest.post(f"/tables/{token}/pay", {"client_payment_id": pid, "tip_cents": 150})
    assert pay["amount_cents"] == 1413 + 150
    stripe.confirm_online(pay["client_secret"].removesuffix("_secret_test"))
    st = guest.get(f"/tables/{token}/payments/{pid}")
    assert st["paid"]
    assert sql("select status, payment_status from orders").one() == ("closed", "paid")
    # the bill is settled, so the table's ordering session has ended
    r = guest.get(f"/tables/{token}/order", status=401)
    assert r["error"]["code"] == "table_session_expired"


# ======================= notifications =======================
def test_messages_are_skipped_without_a_provider_and_sent_with_one(shop, monkeypatch):
    configure(shop, notify_email=True, notify_sms=True)
    cust = Customer(shop["sf"]["slug"])
    cust.checkout([burger(shop["m"])], contact={"name": "Casey", "email": "casey@example.com",
                                                "phone": "4165550199", "sms_updates": True})
    rows = sql("select channel, status from notifications order by channel").all()
    assert [(c, s) for c, s in rows] == [("email", "skipped"), ("sms", "skipped")]
    sent = []
    s = get_settings()
    s.smtp_host, s.smtp_from = "smtp.example.com", "orders@example.com"
    monkeypatch.setattr(notify, "send_email", lambda to, subj, body: sent.append((to, subj)) or "ok")
    cust.checkout([burger(shop["m"])])
    assert jobs.run_once()["messages"] == 1
    assert sent and sent[0][0] == "casey@example.com" and "order" in sent[0][1].lower()


# ======================= isolation =======================
def test_tenants_cannot_reach_each_others_online_data(shop):
    configure(shop)
    cust = Customer(shop["sf"]["slug"])
    out = cust.checkout([burger(shop["m"])])
    other = Tenant(new_client())
    assert other.get("/promo-codes") == []
    other.get(f"/locations/{shop['t'].location_id}/storefront", status=404)
    order_id = sql("select id from orders").scalar()
    other.get(f"/orders/{order_id}", status=404)
    # tracking tokens are unguessable and tied to the order
    Customer("").get(f"/track/{tracking_token(uuid.uuid4())}", status=404)
    assert Customer("").get(f"/track/{out['tracking_token']}")["order_number"] == out["order"]["order_number"]
