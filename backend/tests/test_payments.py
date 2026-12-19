import hashlib
import hmac
import json
import os
import time
import uuid

import pytest
from payment_double import FakeStripe
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.modules.payments.gateway import set_provider
from app.modules.payments.provider import ProviderError
from app.modules.payments.router import process_event
from conftest import Tenant, Terminal, new_client


def cid() -> str:
    return uuid.uuid4().hex


@pytest.fixture
def stripe():
    fake = FakeStripe()
    set_provider(fake)
    yield fake
    set_provider(None)


@pytest.fixture
def shop(tenant: Tenant, stripe: FakeStripe):
    """A restaurant ready to take cash and cards: onboarded merchant account, a simulated reader
    set as the terminal's default, a server (1234) signed in, and a manager (9999)."""
    m = tenant.simple_menu()
    tenant.patch(f"/locations/{tenant.location_id}", {"address_line1": "1 King St W", "postal_code": "M5H 1A1"})
    tenant.patch(f"/restaurants/{tenant.restaurant_id}", {"gst_hst_number": "123456789RT0001"})
    acct = tenant.post(f"/restaurants/{tenant.restaurant_id}/merchant-account", status=201)
    assert acct["status"] == "onboarding" and not acct["charges_enabled"]
    link = tenant.post(f"/restaurants/{tenant.restaurant_id}/merchant-account/onboarding-link")
    assert link["url"].startswith("https://connect.stripe.com/")
    stripe.complete_onboarding(acct["provider_account_id"])
    acct = tenant.post(f"/restaurants/{tenant.restaurant_id}/merchant-account/sync")
    assert acct["status"] == "active" and acct["charges_enabled"]
    reader = tenant.post("/readers", {"location_id": tenant.location_id, "registration_code": "simulated-wpe",
                                      "label": "Front counter"}, 201)
    assert reader["is_simulated"] and reader["status"] == "online"
    tenant.employee("Server", "1234", first_name="Sam")
    tenant.employee("Manager", "9999", first_name="Mia")
    term = tenant.terminal()
    device = tenant.get("/devices")[0]
    tenant.put(f"/devices/{device['id']}/default-reader", {"reader_id": reader["id"]}, status=204)
    term.login("1234")
    return {"m": m, "term": term, "tenant": tenant, "reader": reader, "stripe": stripe, "acct": acct}


def sent_order(term: Terminal, m, *items) -> dict:
    """Burger + large coffee by default: 12.50 + 3.25 = 15.75, HST 2.05 -> 17.80."""
    items = items or ({"product_id": m["burger"]["id"],
                       "modifiers": [{"modifier_id": m["doneness"]["modifiers"][0]["id"]}]},
                      {"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][1]["id"]})
    order = term.post("/orders", {"channel": "takeout", "items": list(items)}, status=201)
    return term.post(f"/orders/{order['id']}/send")


def pay(term: Terminal, order_id: str, status=201, **body):
    body.setdefault("client_payment_id", cid())
    body.setdefault("method", "cash")
    return term.post(f"/orders/{order_id}/payments", body, status=status)


# ---------------- cash ----------------
def test_cash_payment_with_tip_and_change_closes_the_order(shop):
    term, m = shop["term"], shop["m"]
    order = sent_order(term, m)
    assert order["total_cents"] == 1780
    r = pay(term, order["id"], amount_cents=1780, tip_cents=300, tendered_cents=2500)
    p, o = r["payment"], r["order"]
    assert p["state"] == "succeeded" and p["change_cents"] == 2500 - 2080
    assert o["status"] == "closed" and o["payment_status"] == "paid"
    assert (o["paid_cents"], o["tip_cents"], o["balance_due_cents"]) == (1780, 300, 0)
    # nothing more can be paid on a closed order
    pay(term, order["id"], status=409, amount_cents=100)


def test_cash_validation(shop):
    term, m = shop["term"], shop["m"]
    order = sent_order(term, m)
    pay(term, order["id"], status=400, amount_cents=1781)  # more than the balance
    pay(term, order["id"], status=400, amount_cents=1780, tendered_cents=1000)  # not enough cash
    pay(term, order["id"], status=400, amount_cents=500, tip_cents=600)  # tip larger than the amount
    shop["tenant"].patch(f"/locations/{shop['tenant'].location_id}/payment-settings", {"tips_enabled": False})
    pay(term, order["id"], status=400, amount_cents=500, tip_cents=100)


def test_cash_round_to_nearest_five_cents():
    from app.modules.payments.service import cash_round

    assert [cash_round(c) for c in (1000, 1001, 1002, 1003, 1004, 1005, 1006, 1007, 1008, 1009)] == \
        [1000, 1000, 1000, 1005, 1005, 1005, 1005, 1005, 1010, 1010]
    assert (cash_round(1), cash_round(2), cash_round(3)) == (0, 0, 5)


def test_cash_total_is_rounded_but_the_bill_is_settled_in_full(shop):
    term, m = shop["term"], shop["m"]
    order = sent_order(term, m)  # 17.80
    # 17.80 + 0.03 tip = 17.83 -> 17.85 in cash
    r = pay(term, order["id"], amount_cents=1780, tip_cents=3, tendered_cents=2000)
    p, o = r["payment"], r["order"]
    assert (p["rounding_cents"], p["change_cents"]) == (2, 2000 - 1785)
    assert o["status"] == "closed" and o["balance_due_cents"] == 0 and o["paid_cents"] == 1780
    receipt = term.get(f"/orders/{order['id']}/receipt")
    assert receipt["payments"][0]["rounding_cents"] == 2 and receipt["payments"][0]["cash_cents"] == 1785
    # rounded down: 17.80 + 0.01 tip = 17.81 -> 17.80; exact change is enough
    order = sent_order(term, m)
    p = pay(term, order["id"], amount_cents=1780, tip_cents=1, tendered_cents=1780)["payment"]
    assert (p["rounding_cents"], p["change_cents"]) == (-1, 0)
    # less than the rounded total is refused, with the amount to ask for
    order = sent_order(term, m)
    err = pay(term, order["id"], status=400, amount_cents=1780, tip_cents=3, tendered_cents=1784)
    assert err["error"]["details"]["cash_due_cents"] == 1785


def test_cash_refund_is_rounded_too(shop):
    term, m = shop["term"], shop["m"]
    order = sent_order(term, m)
    p = pay(term, order["id"], amount_cents=1780)["payment"]
    r = term.post(f"/payments/{p['id']}/refunds", {"client_refund_id": cid(), "amount_cents": 333,
                                                   "reason": "Cold coffee", "approval": {"pin": "9999"}}, status=201)
    assert r["refund"]["amount_cents"] == 333 and r["refund"]["rounding_cents"] == 2  # 3.35 handed back
    assert r["payment"]["refunded_cents"] == 333


def test_payment_retry_with_same_id_is_idempotent(shop):
    term, m = shop["term"], shop["m"]
    order = sent_order(term, m)
    key = cid()
    a = pay(term, order["id"], client_payment_id=key, amount_cents=500)["payment"]
    b = pay(term, order["id"], client_payment_id=key, amount_cents=500)["payment"]
    assert a["id"] == b["id"]
    assert term.get(f"/orders/{order['id']}")["paid_cents"] == 500


def test_order_stays_open_until_unsent_items_are_sent(shop):
    term, m = shop["term"], shop["m"]
    order = term.post("/orders", {"channel": "takeout", "items": [{"product_id": m["beer"]["id"]}]}, status=201)
    o = pay(term, order["id"], amount_cents=order["total_cents"])["order"]
    assert o["status"] == "open" and o["payment_status"] == "paid" and o["balance_due_cents"] == 0
    term.post(f"/orders/{order['id']}/send")
    assert term.post(f"/orders/{order['id']}/close")["status"] == "closed"


# ---------------- split bills ----------------
def test_split_evenly_and_pay_each_share(shop):
    term, m = shop["term"], shop["m"]
    order = sent_order(term, m)
    split = term.post(f"/orders/{order['id']}/split", {"mode": "even", "ways": 3})
    amounts = [s["amount_cents"] for s in split["shares"]]
    assert amounts == [594, 593, 593] and sum(amounts) == 1780
    for s in split["shares"]:
        o = pay(term, order["id"], amount_cents=s["amount_cents"], split_label=s["label"])["order"]
    assert o["status"] == "closed" and o["paid_cents"] == 1780


def test_split_by_seat_and_by_items(shop):
    term, m = shop["term"], shop["m"]
    order = term.post("/orders", {"channel": "dine_in", "items": [
        {"product_id": m["beer"]["id"], "seat": 1},
        {"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][0]["id"], "seat": 2},
        {"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][0]["id"]}]}, status=201)
    seats = term.post(f"/orders/{order['id']}/split", {"mode": "seats"})["shares"]
    assert [s["label"] for s in seats] == ["Seat 1", "Seat 2", "No seat"]
    assert sum(s["amount_cents"] for s in seats) == order["total_cents"]
    # 8.00 + 13% HST = 9.04 on its own; per-seat rounding is evened out so the seats add up exactly
    assert abs(seats[0]["amount_cents"] - 904) <= 1
    beer_id = order["items"][0]["id"]
    items = term.post(f"/orders/{order['id']}/split", {"mode": "items", "item_ids": [beer_id]})["shares"]
    assert items[0]["amount_cents"] == 904
    pay(term, order["id"], amount_cents=904, split_label="Seat 1")
    rest = term.post(f"/orders/{order['id']}/split", {"mode": "even", "ways": 2})["shares"]
    assert sum(s["amount_cents"] for s in rest) == order["total_cents"] - 904


# ---------------- cards (Stripe Terminal, simulated reader) ----------------
def test_card_payment_on_simulated_reader(shop):
    term, m, stripe = shop["term"], shop["m"], shop["stripe"]
    cfg = term.get("/pos/payments/config")
    assert cfg["card_enabled"] and cfg["test_mode"] and cfg["default_reader_id"] == shop["reader"]["id"]
    order = sent_order(term, m)
    r = pay(term, order["id"], method="card_present", amount_cents=1780, tip_cents=267)
    p = r["payment"]
    assert p["state"] == "pending" and p["provider_ref"].startswith("pi_") and p["reader_id"] == shop["reader"]["id"]
    assert stripe.intents[p["provider_ref"]].amount_cents == 2047  # tip is charged on the card
    # the reader is busy until this payment ends
    other = sent_order(term, m)
    pay(term, other["id"], status=409, method="card_present", amount_cents=1)
    assert term.post(f"/payments/{p['id']}/sync")["payment"]["state"] == "pending"

    r = term.post(f"/payments/{p['id']}/simulate", {"card": "visa"})
    p, o = r["payment"], r["order"]
    assert p["state"] == "succeeded" and p["card_brand"] == "visa" and p["card_last4"] == "4242"
    assert p["entry_mode"] == "contactless_emv"
    assert o["status"] == "closed" and o["tip_cents"] == 267

    kinds = [e["kind"] for e in shop["tenant"].get(f"/payments/{p['id']}/events")]
    assert kinds == ["payment.created", "payment.sent_to_reader", "payment.succeeded"]
    receipt = term.get(f"/orders/{order['id']}/receipt")
    assert receipt["business"]["gst_hst_number"] == "123456789RT0001"
    assert receipt["payments"][0]["receipt"]["dedicated_file_name"] == "A0000000031010"
    assert "1 King St W" in receipt["business"]["address"]


def test_declined_card_then_retry(shop):
    term, m = shop["term"], shop["m"]
    order = sent_order(term, m)
    p = pay(term, order["id"], method="card_present", amount_cents=1780)["payment"]
    r = term.post(f"/payments/{p['id']}/simulate", {"card": "declined"})
    assert r["payment"]["state"] == "failed" and r["payment"]["failure_code"] == "card_declined"
    assert r["order"]["balance_due_cents"] == 1780 and r["order"]["status"] == "open"
    p2 = pay(term, order["id"], method="card_present", amount_cents=1780)["payment"]
    assert term.post(f"/payments/{p2['id']}/simulate", {"card": "mastercard"})["order"]["status"] == "closed"


def test_cancel_card_payment(shop):
    term, m = shop["term"], shop["m"]
    order = sent_order(term, m)
    p = pay(term, order["id"], method="card_present", amount_cents=1000)["payment"]
    r = term.post(f"/payments/{p['id']}/cancel")
    assert r["payment"]["state"] == "canceled" and r["order"]["balance_due_cents"] == 1780
    assert shop["stripe"].intents[p["provider_ref"]].status == "canceled"
    term.post(f"/payments/{p['id']}/cancel", status=409)


def test_reader_error_fails_the_attempt(shop):
    term, m, stripe = shop["term"], shop["m"], shop["stripe"]
    order = sent_order(term, m)
    stripe.fail_next = "process"
    p = pay(term, order["id"], method="card_present", amount_cents=1780)["payment"]
    assert p["state"] == "failed" and p["failure_code"] == "terminal_reader_offline"
    assert stripe.intents[p["provider_ref"]].status == "canceled"


def test_cards_unavailable_without_a_provider(tenant: Tenant):
    set_provider(None)
    tenant.employee("Server", "1234")
    term = tenant.terminal()
    term.login("1234")
    cfg = term.get("/pos/payments/config")
    if os.environ.get("POS_STRIPE_SECRET_KEY"):
        pytest.skip("a real Stripe key is configured")
    assert not cfg["card_enabled"] and cfg["card_unavailable_reason"] == "Card payments are not configured on this server"
    assert cfg["cash_enabled"]
    st = tenant.get(f"/restaurants/{tenant.restaurant_id}/payments-status")
    assert st == {"card_provider_configured": False, "test_mode": False, "merchant_account": None}
    tenant.post(f"/restaurants/{tenant.restaurant_id}/merchant-account", status=400)


# ---------------- refunds ----------------
def test_cash_refund_needs_manager_approval(shop):
    term, m, tenant = shop["term"], shop["m"], shop["tenant"]
    order = sent_order(term, m)
    p = pay(term, order["id"], amount_cents=1780, tip_cents=200)["payment"]
    body = {"client_refund_id": cid(), "amount_cents": 500, "reason": "Cold coffee"}
    err = term.post(f"/payments/{p['id']}/refunds", body, status=403)
    assert err["error"]["code"] == "approval_required"
    term.post(f"/payments/{p['id']}/refunds", {**body, "approval": {"pin": "1234"}}, status=403)
    r = term.post(f"/payments/{p['id']}/refunds", {**body, "approval": {"pin": "9999"}}, status=201)
    assert r["refund"]["state"] == "succeeded" and r["payment"]["refunded_cents"] == 500
    assert r["order"]["payment_status"] == "partially_refunded"
    assert (r["order"]["paid_cents"], r["order"]["tip_cents"]) == (1280, 200)
    # cannot refund more than is left (1980 charged - 500)
    term.post(f"/payments/{p['id']}/refunds", {"client_refund_id": cid(), "amount_cents": 1481, "reason": "x y",
                                               "approval": {"pin": "9999"}}, status=400)
    r = term.post(f"/payments/{p['id']}/refunds", {"client_refund_id": cid(), "amount_cents": 1480, "reason": "Rest",
                                                   "approval": {"pin": "9999"}}, status=201)
    assert r["order"]["payment_status"] == "refunded" and r["order"]["refunded_cents"] == 1980
    actions = [a["action"] for a in tenant.get("/audit-logs")["items"]]
    assert "payment.refunded" in actions


def test_card_refund_and_interac_refund_on_reader(shop):
    term, m, stripe, tenant = shop["term"], shop["m"], shop["stripe"], shop["tenant"]
    order = sent_order(term, m)
    visa = pay(term, order["id"], method="card_present", amount_cents=1000)["payment"]
    term.post(f"/payments/{visa['id']}/simulate", {"card": "visa"})
    debit = pay(term, order["id"], method="card_present", amount_cents=780)["payment"]
    debit = term.post(f"/payments/{debit['id']}/simulate", {"card": "interac"})["payment"]
    assert debit["card_network"] == "interac"

    # an owner refunds the credit card from the back office (no reader needed)
    r = tenant.post(f"/payments/{visa['id']}/refunds", {"client_refund_id": cid(), "amount_cents": 1000,
                                                        "reason": "Wrong order"}, status=201)
    assert r["refund"]["state"] == "succeeded" and r["refund"]["provider_ref"].startswith("re_")

    # Interac must be refunded with the card at a reader
    r = term.post(f"/payments/{debit['id']}/refunds", {"client_refund_id": cid(), "amount_cents": 780,
                                                       "reason": "Wrong order", "approval": {"pin": "9999"}},
                  status=201)
    assert r["refund"]["state"] == "pending"
    stripe.tap_for_refund()
    r = term.post(f"/refunds/{r['refund']['id']}/sync")
    assert r["refund"]["state"] == "succeeded" and r["order"]["payment_status"] == "refunded"


# ---------------- order rules with payments ----------------
def test_paid_orders_cannot_be_voided_or_discounted_below_paid(shop):
    term, m = shop["term"], shop["m"]
    order = sent_order(term, m)
    pay(term, order["id"], amount_cents=1500)
    term.post(f"/orders/{order['id']}/void", {"reason": "test", "approval": {"pin": "9999"}}, status=409)
    err = term.post(f"/orders/{order['id']}/discount", {"type": "percent", "value": "50", "reason": "VIP",
                                                         "approval": {"pin": "9999"}}, status=409)
    assert err["error"]["code"] == "total_below_paid"


# ---------------- history, permissions, isolation ----------------
def test_transactions_list_and_permissions(shop):
    term, m, tenant = shop["term"], shop["m"], shop["tenant"]
    order = sent_order(term, m)
    pay(term, order["id"], amount_cents=780, tip_cents=100)
    pay(term, order["id"], amount_cents=1000)
    page = tenant.get("/payments")
    assert page["total"] == 2 and page["totals"] == {"amount_cents": 1780, "tip_cents": 100, "refunded_cents": 0}
    assert page["items"][0]["order_number"] == order["order_number"]
    assert page["items"][0]["employee_name"] == "Sam"
    term.get("/payments", status=403)  # servers do not see the location's transaction history
    assert len(term.get(f"/orders/{order['id']}/payments")) == 2


def test_other_tenants_cannot_see_payments(shop):
    term, m = shop["term"], shop["m"]
    order = sent_order(term, m)
    p = pay(term, order["id"], amount_cents=500)["payment"]
    other = Tenant(new_client())
    other.get(f"/payments/{p['id']}", status=404)
    assert other.get("/payments")["total"] == 0
    other.post(f"/payments/{p['id']}/refunds", {"client_refund_id": cid(), "amount_cents": 1, "reason": "hack"},
               status=404)


def test_payment_history_is_immutable(shop):
    term, m, tenant = shop["term"], shop["m"], shop["tenant"]
    pay(term, sent_order(term, m)["id"], amount_cents=500)
    engine = create_engine(os.environ["POS_DATABASE_URL"])
    with engine.connect() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tenant.me["tenant_id"]})
        assert c.execute(text("SELECT count(*) FROM payment_events")).scalar() == 2
        for stmt in ("UPDATE payment_events SET amount_cents = 1", "DELETE FROM payment_events",
                     "DELETE FROM payments"):
            with pytest.raises(DBAPIError, match="permission denied"):
                c.execute(text(stmt))
            c.rollback()
            c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tenant.me["tenant_id"]})
    engine.dispose()


def test_merchant_account_is_owner_only(shop):
    tenant = shop["tenant"]
    tenant.employee("Manager", "5555", first_name="Max", email="max@example.com", password="manager-pass-123")
    from conftest import API, ok
    c = new_client()
    tok = ok(c.post(f"{API}/auth/login", json={"email": "max@example.com", "password": "manager-pass-123"}))
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    assert c.post(f"{API}/restaurants/{tenant.restaurant_id}/merchant-account/onboarding-link", headers=h).status_code == 403
    assert c.get(f"{API}/readers", headers=h).status_code == 200


# ---------------- webhooks ----------------
def test_webhook_signature_verification():
    from app.modules.payments.stripe_provider import StripeProvider

    provider = StripeProvider("sk_test_not_used_for_network", "whsec_unit_test_secret")
    payload = json.dumps({"id": "evt_1", "object": "event", "type": "payment_intent.succeeded",
                          "data": {"object": {"id": "pi_1", "object": "payment_intent"}}}).encode()
    ts = int(time.time())
    sig = hmac.new(b"whsec_unit_test_secret", f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    event = provider.verify_webhook(payload, f"t={ts},v1={sig}")
    assert event["id"] == "evt_1" and event["type"] == "payment_intent.succeeded"
    with pytest.raises(ProviderError):
        provider.verify_webhook(payload, f"t={ts},v1={'0' * 64}")
    with pytest.raises(ProviderError):
        provider.verify_webhook(payload + b" ", f"t={ts},v1={sig}")


def test_webhook_moves_payment_and_is_deduplicated(shop):
    term, m, stripe = shop["term"], shop["m"], shop["stripe"]
    order = sent_order(term, m)
    p = pay(term, order["id"], method="card_present", amount_cents=1780)["payment"]
    stripe.simulate_card_tap(None, stripe.intents and next(iter(stripe.readers)), card="visa")
    event = {"id": "evt_" + cid(), "type": "payment_intent.succeeded", "account": shop["acct"]["provider_account_id"],
             "livemode": False, "data": {"object": {"id": p["provider_ref"]}}}
    assert process_event(stripe, event) == "processed"
    assert process_event(stripe, event) == "duplicate"
    assert term.get(f"/orders/{order['id']}")["status"] == "closed"
    unknown = {**event, "id": "evt_" + cid(), "data": {"object": {"id": "pi_unknown"}}}
    assert process_event(stripe, unknown) == "ignored"
    acct_evt = {"id": "evt_" + cid(), "type": "account.updated", "data": {"object": {
        "id": shop["acct"]["provider_account_id"]}}}
    assert process_event(stripe, acct_evt) == "processed"
