"""Phase 8b: trials, read-only accounts, billing by hand (mark paid) and Stripe Billing webhooks (recorded test-mode
payloads, signed with a test secret)."""
import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from app.core.config import get_settings
from app.modules.platform import billing, billing_stripe
from tests.conftest import API, Tenant, new_client, ok, owner_engine
from tests.test_catering import cater, details  # noqa: F401  (fixture)
from tests.test_customers import burger
from tests.test_online import Customer, configure, shop  # noqa: F401  (fixture)
from tests.test_platform_8a import Staff, error

SECRET = "whsec_test_billing_secret"


def sql(q: str, **params):
    with owner_engine.begin() as c:
        return c.execute(text(q), params)


def set_sub(tenant: Tenant, **cols) -> None:
    sets = ", ".join(f"{k} = :{k}" for k in cols)
    sql(f"UPDATE tenant_subscriptions SET {sets} WHERE tenant_id = :t", t=tenant.me["tenant_id"], **cols)


def end_trial(tenant: Tenant) -> None:
    set_sub(tenant, trial_ends_at=datetime.now(UTC) - timedelta(minutes=1))


def bill(tenant: Tenant) -> dict:
    return tenant.get("/auth/me")["billing"]


@pytest.fixture
def staff() -> Staff:
    return Staff("billing-owner@tablyx.example")


@pytest.fixture
def billing_staff() -> Staff:
    return Staff("billing-desk@tablyx.example", role="billing", name="Bo Billing")


@pytest.fixture
def pos(tenant: Tenant):
    m = tenant.simple_menu()
    tenant.employee("Server", "1234", first_name="Sam")
    term = tenant.terminal()
    term.login("1234")
    return {"t": tenant, "m": m, "term": term}


@pytest.fixture(autouse=True)
def _restore():
    s = get_settings()
    saved = s.stripe_billing_webhook_secret
    yield
    s.stripe_billing_webhook_secret = saved
    billing_stripe.set_client(None)
    sql("UPDATE plans SET stripe_product_id = NULL, stripe_price_id = NULL, stripe_extra_location_price_id = NULL")


# ======================= trials =======================
def test_a_new_sign_up_starts_a_14_day_trial(tenant: Tenant):
    b = bill(tenant)
    assert b["state"] == "trialing" and b["days_left"] == 14 and not b["read_only"] and b["message"] is None
    s = tenant.get("/subscription")
    assert s["billing"]["state"] == "trialing" and s["plan"]["code"] == "group"  # the tests sign up on Group
    assert s["billing"]["province"] == "ON" and s["billing"]["taxes"][0]["name"] == "HST"
    assert s["billing"]["online_payment"] is False


def test_trial_end_makes_the_account_read_only_but_open_orders_can_finish(pos):
    t, m, term = pos["t"], pos["m"], pos["term"]
    order = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, 201)
    end_trial(t)
    b = bill(t)
    assert b["state"] == "read_only" and b["reason"] == "trial_ended" and "trial has ended" in b["message"]
    r = term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, 403)
    assert error(r) == "account_read_only"
    # the order already open is finished and paid
    order = term.post(f"/orders/{order['id']}/send")
    term.post(f"/orders/{order['id']}/payments", {"client_payment_id": uuid.uuid4().hex, "method": "cash",
                                                  "amount_cents": order["total_cents"]}, 201)
    assert term.get(f"/orders/{order['id']}")["status"] == "closed"
    # sign-in, reports and the plan page still work
    t.get("/orders")
    t.get("/subscription")
    t.get("/analytics/today", params={"location_id": t.location_id})


def test_read_only_closes_online_ordering(shop):  # noqa: F811
    configure(shop)
    web = Customer(shop["sf"]["slug"])
    assert web.store()["accepting_orders"] is True
    end_trial(shop["t"])
    assert web.store()["accepting_orders"] is False
    r = web.checkout([burger(shop["m"])], status=409)
    assert error(r) == "store_paused"


def test_read_only_closes_catering(cater):  # noqa: F811
    t = cater["t"]
    end_trial(t)
    r = t.post("/catering/events", {"location_id": t.location_id, "lines": [
        {"kind": "package", "package_id": cater["lunch"]["id"], "quantity": 20}], **details()}, 403)
    assert error(r) == "account_read_only"


def test_the_billing_job_records_the_change_and_sends_reminders(staff: Staff, tenant: Tenant):
    tid = tenant.me["tenant_id"]
    set_sub(tenant, trial_ends_at=datetime.now(UTC) + timedelta(days=3, hours=12))
    billing.run_all()
    billing.run_all()  # once only
    kinds = [r.kind for r in sql("SELECT kind FROM notifications WHERE tenant_id = :t", t=tid)]
    assert kinds == ["billing_trial_reminder"]
    end_trial(tenant)
    billing.run_all()
    row = sql("SELECT state, read_only_reason FROM tenant_subscriptions WHERE tenant_id = :t", t=tid).one()
    assert (row.state, row.read_only_reason) == ("read_only", "trial_ended")
    kinds = [r.kind for r in sql("SELECT kind FROM notifications WHERE tenant_id = :t ORDER BY created_at", t=tid)]
    assert kinds == ["billing_trial_reminder", "billing_read_only"]
    actions = [a["action"] for a in staff.get("/platform/audit", params={"tenant_id": tid})]
    assert "billing.read_only" in actions
    row = next(r for r in staff.get("/platform/tenants", params={"billing": "read_only"}) if r["id"] == tid)
    assert "read_only" in row["flags"] and staff.get("/platform/overview")["by_billing"]["read_only"] >= 1


def test_a_trial_can_be_extended_even_after_it_ended(billing_staff: Staff, pos):
    t, term, m = pos["t"], pos["term"], pos["m"]
    tid = t.me["tenant_id"]
    end_trial(t)
    billing.run_all()
    out = billing_staff.post(f"/platform/tenants/{tid}/trial",
                             {"trial_ends_on": (date.today() + timedelta(days=7)).isoformat(),
                              "reason": "Owner asked for a week more"})
    assert out["billing"]["state"] == "trialing" and out["billing"]["days_left"] == 8
    term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, 201)
    support = Staff("support-bill@tablyx.example", role="support")
    support.post(f"/platform/tenants/{tid}/trial", {"trial_ends_on": date.today().isoformat(), "reason": "nope!"}, 403)


def test_beta_testers_are_never_read_only_before_their_date(tenant: Tenant):
    tid = tenant.me["tenant_id"]
    sql("UPDATE tenants SET beta_until = :d WHERE id = :t", d=date.today() + timedelta(days=30), t=tid)
    end_trial(tenant)
    b = bill(tenant)
    assert b["state"] == "beta" and not b["read_only"] and b["days_left"] == 31
    # the trial runs on to the end of the beta, then the account follows billing
    sql("UPDATE tenants SET beta_until = :d WHERE id = :t", d=date.today() - timedelta(days=1), t=tid)
    assert bill(tenant)["state"] == "read_only"


def test_tenants_from_before_billing_are_active_with_no_end(tenant: Tenant):
    sql("DELETE FROM tenant_subscriptions WHERE tenant_id = :t", t=tenant.me["tenant_id"])
    assert bill(tenant)["state"] == "active"


# ======================= billing by hand =======================
def test_marking_an_invoice_paid_makes_a_read_only_tenant_active(billing_staff: Staff, pos):
    t, term, m = pos["t"], pos["term"], pos["m"]
    tid = t.me["tenant_id"]
    end_trial(t)
    start = date.today()
    out = billing_staff.post(f"/platform/tenants/{tid}/invoices", {"period_start": start.isoformat()}, 201)
    inv = out["invoice"]
    # Group 299.00 + 13% HST (Ontario)
    assert inv["status"] == "open" and inv["subtotal_cents"] == 29900 and inv["tax_cents"] == 3887
    assert inv["total_cents"] == 33787 and inv["number"].startswith("TBX-") and inv["tax_lines"][0]["rate_bps"] == 1300
    assert out["billing"]["state"] == "read_only"
    billing_staff.post(f"/platform/tenants/{tid}/invoices/{inv['id']}/paid", {"method": "etransfer"}, 422)
    out = billing_staff.post(f"/platform/tenants/{tid}/invoices/{inv['id']}/paid",
                             {"method": "etransfer", "reference": "INTERAC C1AbCd"})
    assert out["invoice"]["status"] == "paid" and out["invoice"]["paid_via"] == "manual"
    assert out["billing"]["state"] == "active" and out["billing"]["paid_through"] == inv["period_end"]
    assert t.get("/auth/me")["tenant_status"] == "active"
    term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, 201)
    assert error(billing_staff.post(f"/platform/tenants/{tid}/invoices/{inv['id']}/paid",
                                    {"method": "cheque", "reference": "123"}, 409)) == "invoice_not_open"
    # the owner sees it; a manager does not
    mine = t.get("/subscription/invoices")
    assert [i["number"] for i in mine] == [inv["number"]] and mine[0]["status"] == "paid"
    owner = Staff("owner-bill@tablyx.example")
    actions = [a["action"] for a in owner.get("/platform/audit", params={"tenant_id": tid})]
    assert {"billing.invoice_created", "billing.marked_paid"} <= set(actions)
    across = owner.get("/platform/invoices", params={"status": "paid"})
    assert any(i["number"] == inv["number"] and i["tenant_name"] == "Maple Group Inc." for i in across)


def test_recording_a_payment_in_one_step_and_voiding(billing_staff: Staff, tenant: Tenant):
    tid = tenant.me["tenant_id"]
    out = billing_staff.post(f"/platform/tenants/{tid}/invoices", {
        "period_start": "2027-01-31", "subtotal_cents": 10000, "description": "January, agreed price",
        "paid": {"method": "cheque", "reference": "Cheque 0042", "paid_on": date.today().isoformat()}}, 201)
    assert out["invoice"]["period_end"] == "2027-02-28" and out["invoice"]["status"] == "paid"
    assert out["billing"]["state"] == "active"
    other = billing_staff.post(f"/platform/tenants/{tid}/invoices", {"period_start": "2027-03-01"}, 201)["invoice"]
    billing_staff.post(f"/platform/tenants/{tid}/invoices/{other['id']}/void", {"reason": "made twice"})
    billing_staff.post(f"/platform/tenants/{tid}/invoices/{other['id']}/void", {"reason": "made twice"}, 409)
    support = Staff("support-bill2@tablyx.example", role="support")
    support.post(f"/platform/tenants/{tid}/invoices", {"period_start": "2027-01-01"}, 403)


def test_gst_by_province_and_extra_locations(billing_staff: Staff, tenant: Tenant):
    tid = tenant.me["tenant_id"]
    billing_staff.post(f"/platform/tenants/{tid}/billing-province", {"province": "AB", "reason": "Head office"})
    for i in range(3):
        tenant.post("/locations", {"restaurant_id": tenant.restaurant_id, "name": f"Site {i}", "province": "AB"},
                    201)
    inv = billing_staff.post(f"/platform/tenants/{tid}/invoices", {"period_start": "2027-01-01"}, 201)["invoice"]
    # Group: 299 for 3 locations + 99 for the 4th; 5% GST in Alberta
    assert inv["subtotal_cents"] == 29900 + 9900 and inv["tax_lines"] == [
        {"name": "GST", "rate_bps": 500, "amount_cents": 1990}] and "1 extra location" in inv["description"]


def test_a_hand_paid_period_that_runs_out_goes_past_due_then_read_only(billing_staff: Staff, tenant: Tenant):
    tid = tenant.me["tenant_id"]
    billing_staff.post(f"/platform/tenants/{tid}/invoices", {
        "period_start": "2026-01-01", "paid": {"method": "etransfer", "reference": "ref 1"}}, 201)
    set_sub(tenant, paid_through=date.today() - timedelta(days=2))
    b = bill(tenant)
    assert b["state"] == "past_due" and b["reason"] == "period_ended" and b["days_left"] == 6
    billing.run_all()
    row = sql("SELECT state, read_only_reason FROM tenant_subscriptions WHERE tenant_id = :t", t=tid).one()
    assert (row.state, row.read_only_reason) == ("past_due", "period_ended")
    set_sub(tenant, grace_ends_at=datetime.now(UTC) - timedelta(minutes=1))
    b = bill(tenant)
    assert b["state"] == "read_only" and b["reason"] == "period_ended"


# ======================= Stripe Billing =======================
class FakeStripeBilling:
    def __init__(self):
        self.calls: list[tuple] = []

    def sync_plan(self, plan):
        self.calls.append(("sync", plan.code))
        return f"prod_{plan.code}", f"price_{plan.code}", f"price_{plan.code}_loc"

    def customer(self, *, tenant, email):
        self.calls.append(("customer", email))
        return "cus_TEST123"

    def checkout(self, *, customer, items, tenant_id, success_url, cancel_url):
        self.calls.append(("checkout", customer, items))
        return "https://checkout.stripe.com/c/pay/cs_test_123"

    def portal(self, *, customer, return_url):
        return "https://billing.stripe.com/p/session/test_123"


def signed(event: dict, secret: str = SECRET, at: int | None = None) -> tuple[bytes, dict]:
    payload = json.dumps(event).encode()
    ts = at or int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return payload, {"stripe-signature": f"t={ts},v1={sig}", "content-type": "application/json"}


def deliver(event: dict, status: int = 200, **kw) -> dict:
    payload, headers = signed(event, **kw)
    return ok(new_client().post(f"{API}/billing/stripe/webhook", content=payload, headers=headers), status)


def evt(etype: str, obj: dict, created: int | None = None, eid: str | None = None) -> dict:
    return {"id": eid or f"evt_{uuid.uuid4().hex[:24]}", "object": "event", "type": etype, "livemode": False,
            "created": created or int(time.time()), "api_version": "2025-06-30.basil", "data": {"object": obj}}


def invoice_obj(tid: str, status: str, amount: int = 29900, iid: str = "in_TEST1") -> dict:
    start = int(time.time())
    return {"id": iid, "object": "invoice", "customer": "cus_TEST123", "status": status, "currency": "cad",
            "subtotal": amount, "subtotal_excluding_tax": amount, "total": amount + amount * 13 // 100,
            "hosted_invoice_url": "https://invoice.stripe.com/i/test", "invoice_pdf": "https://pay.stripe.com/pdf",
            "status_transitions": {"paid_at": start if status == "paid" else None},
            "parent": {"subscription_details": {"metadata": {"tenant_id": tid}}},
            "lines": {"data": [{"description": "1 × Tablyx Group (at $299.00 / month)",
                                "period": {"start": start, "end": start + 30 * 86400}}]}}


def test_checkout_and_portal_need_stripe_and_the_owner(pos):
    t = pos["t"]
    assert error(t.post("/subscription/checkout", {}, 409)) == "billing_unavailable"
    fake = FakeStripeBilling()
    billing_stripe.set_client(fake)
    assert error(t.post("/subscription/checkout", {}, 400)) == "plan_not_synced"
    staff = Staff("owner-sync@tablyx.example")
    out = staff.post("/platform/plans/group/stripe-sync")
    assert out["stripe_price_id"] == "price_group"
    r = t.post("/subscription/checkout", {"plan_code": "growth"}, 400)  # growth is not synced
    assert error(r) == "plan_not_synced"
    r = t.post("/subscription/checkout", {})
    assert r["url"].startswith("https://checkout.stripe.com/")
    assert ("checkout", "cus_TEST123", [("price_group", 1)]) in fake.calls
    assert t.post("/subscription/portal")["url"].startswith("https://billing.stripe.com/")
    # a manager cannot pay for the plan
    t.employee("Manager", "4321", first_name="Mia")
    mgr = t.terminal(name="Office")
    mgr.login("4321")
    mgr.post("/subscription/checkout", {}, 403)


def test_stripe_webhooks_move_the_tenant_between_states(staff: Staff, tenant: Tenant):
    get_settings().stripe_billing_webhook_secret = SECRET
    tid = tenant.me["tenant_id"]
    # a bad signature is refused; an unsigned one too
    payload, headers = signed(evt("invoice.paid", {}), secret="whsec_wrong")
    r = ok(new_client().post(f"{API}/billing/stripe/webhook", content=payload, headers=headers), 400)
    assert error(r) == "invalid_signature"
    ok(new_client().post(f"{API}/billing/stripe/webhook", content=b"{}"), 400)

    t0 = int(time.time()) - 100
    done = deliver(evt("checkout.session.completed", {
        "id": "cs_test_1", "object": "checkout.session", "mode": "subscription", "customer": "cus_TEST123",
        "subscription": "sub_TEST1", "client_reference_id": tid}, created=t0))
    assert done["result"] == "processed"
    sub_obj = {"id": "sub_TEST1", "object": "subscription", "customer": "cus_TEST123", "status": "active",
               "metadata": {"tenant_id": tid}, "cancel_at_period_end": False,
               "items": {"data": [{"price": {"id": "price_group"}, "current_period_end": t0 + 30 * 86400}]}}
    deliver(evt("customer.subscription.created", sub_obj, created=t0 + 1))
    paid = evt("invoice.paid", invoice_obj(tid, "paid"), created=t0 + 2)
    assert deliver(paid)["result"] == "processed"
    assert deliver(paid)["result"] == "duplicate"  # a repeated event changes nothing
    b = bill(tenant)
    assert b["state"] == "active"
    invs = tenant.get("/subscription/invoices")
    assert len(invs) == 1 and invs[0]["status"] == "paid" and invs[0]["paid_via"] == "stripe"
    assert invs[0]["hosted_url"] and invs[0]["tax_cents"] == 3887

    # a failed renewal: past due with 7 days of grace, then read-only
    failed = invoice_obj(tid, "open", iid="in_TEST2")
    deliver(evt("invoice.payment_failed", failed, created=t0 + 10))
    b = bill(tenant)
    assert b["state"] == "past_due" and b["days_left"] == 7 and not b["read_only"]
    deliver(evt("invoice.payment_failed", failed, created=t0 + 20))  # Stripe retries: grace is not reset
    set_sub(tenant, grace_ends_at=datetime.now(UTC) - timedelta(minutes=1))
    assert bill(tenant)["state"] == "read_only" and bill(tenant)["reason"] == "payment_failed"
    # the card is updated and the retry succeeds
    deliver(evt("invoice.paid", invoice_obj(tid, "paid", iid="in_TEST2"), created=t0 + 30))
    assert bill(tenant)["state"] == "active"
    # an older event arriving late does not undo it
    late = deliver(evt("customer.subscription.updated", {**sub_obj, "status": "past_due"}, created=t0 + 5))
    assert late["result"] == "ignored" and bill(tenant)["state"] == "active"
    # cancelled: read-only until a plan is chosen again
    deliver(evt("customer.subscription.deleted", {**sub_obj, "status": "canceled"}, created=t0 + 40))
    b = bill(tenant)
    assert b["state"] == "read_only" and b["reason"] == "subscription_ended"
    actions = [a["action"] for a in staff.get("/platform/audit", params={"tenant_id": tid})]
    assert {"billing.invoice_paid", "billing.payment_failed", "billing.subscription_ended"} <= set(actions)
    rows = sql("SELECT status FROM billing_events ORDER BY received_at").all()
    assert {r.status for r in rows} <= {"processed", "ignored"}


def test_unknown_customers_and_unconfigured_webhooks(tenant: Tenant):
    ok(new_client().post(f"{API}/billing/stripe/webhook", content=b"{}"), 404)  # no secret: not configured
    get_settings().stripe_billing_webhook_secret = SECRET
    r = deliver(evt("invoice.paid", {**invoice_obj(str(uuid.uuid4()), "paid"), "customer": "cus_nobody",
                                     "parent": {}}))
    assert r["result"] == "ignored"
