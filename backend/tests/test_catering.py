"""Phase 5: catering. Packages, the event editor (custom menu, dietary needs, delivery), quotes and their private
link, acceptance, deposits and balances (POS and online), the cancellation policy, production scheduling and the
kitchen, and the customer request form. Stripe is the FakeStripe double."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from payment_double import FakeStripe
from sqlalchemy import text

from app.core.config import get_settings
from app.core.deps import utcnow
from app.modules.catering import public as cpublic
from app.modules.online import jobs, public
from app.modules.payments.gateway import set_provider
from app.modules.payments.router import process_event
from conftest import API, Tenant, new_client, ok, owner_engine


def cid() -> str:
    return uuid.uuid4().hex


def sql(q: str, **params):
    with owner_engine.begin() as c:
        return c.execute(text(q), params)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


@pytest.fixture(autouse=True)
def _reset():
    for lim in (public.checkout_limiter, cpublic.request_limiter, cpublic.action_limiter):
        lim.reset()
    s = get_settings()
    saved = s.stripe_publishable_key
    yield
    s.stripe_publishable_key = saved
    set_provider(None)


class Guest:
    """The customer's browser on the public pages."""

    def __init__(self):
        self.c = new_client()

    def get(self, path, status=200):
        return ok(self.c.get(API + "/public" + path), status)

    def post(self, path, json=None, status=200):
        return ok(self.c.post(API + "/public" + path, json=json), status)


@pytest.fixture
def cater(tenant: Tenant):
    t = tenant
    m = t.simple_menu()
    t.patch(f"/locations/{t.location_id}", {"address_line1": "1 King St W", "postal_code": "M5H 1A1",
                                            "phone": "416-555-0100"})
    s = t.get(f"/locations/{t.location_id}/catering-settings")
    assert s["enabled"] is False and s["deposit_percent"] == 25 and len(s["cancellation_policy"]) == 3
    s = t.put(f"/locations/{t.location_id}/catering-settings", {**_settings_body(s), "enabled": True,
                                                                 "delivery_fee_cents": 2500})
    lunch = t.post("/catering/packages", {
        "restaurant_id": t.restaurant_id, "name": "Burger lunch", "pricing": "per_person", "price_cents": 1800,
        "min_quantity": 10, "tax_category_id": t.tax_cats["food"], "dietary_tags": ["halal"],
        "items": [{"product_id": m["burger"]["id"], "quantity": "1"}, {"name": "Garden salad", "quantity": "0.5"}]},
        201)
    platter = t.post("/catering/packages", {
        "restaurant_id": t.restaurant_id, "name": "Coffee box", "pricing": "per_package", "price_cents": 4500,
        "serves": 12, "tax_category_id": t.tax_cats["food"], "items": [{"name": "Coffee (96 oz)", "quantity": "1"}]},
        201)
    t.employee("Server", "1234", first_name="Sam")
    term = t.terminal()
    term.login("1234")
    return {"t": t, "m": m, "lunch": lunch, "platter": platter, "term": term}


def _settings_body(s: dict) -> dict:
    return {k: v for k, v in s.items() if k not in ("location_id", "request_url", "email_configured")}


def details(days: float = 10, **kw) -> dict:
    at = (utcnow() + timedelta(days=days)).replace(second=0, microsecond=0)
    return {"event_name": "Board lunch", "event_at": iso(at), "guest_count": 20, "contact_name": "Dana Lee",
            "contact_email": "dana@example.com", "contact_phone": "(416) 555-0199", "company": "Acme Corp",
            "dietary": {"counts": {"vegetarian": 3, "gluten_free": 1}, "notes": "One severe nut allergy"}, **kw}


def new_event(cater, days: float = 10, lines=None, **kw) -> dict:
    t = cater["t"]
    if lines is None:
        lines = [{"kind": "package", "package_id": cater["lunch"]["id"], "quantity": 20}]
    return t.post("/catering/events", {"location_id": t.location_id, "lines": lines, **details(days, **kw)}, 201)


def token_of(ev: dict) -> str:
    return ev["customer_url"].rsplit("/", 1)[1]


def pay_cash(term, order_id: str, amount: int, status=201):
    return term.post(f"/orders/{order_id}/payments", {"client_payment_id": cid(), "method": "cash",
                                                      "amount_cents": amount}, status=status)


# ======================= settings & packages =======================
def test_settings_validate_the_cancellation_policy_and_need_permission(cater):
    t = cater["t"]
    s = _settings_body(t.get(f"/locations/{t.location_id}/catering-settings"))
    bad = [{"min_hours": 72, "keep": "deposit"}]  # no tier for short notice
    err = t.put(f"/locations/{t.location_id}/catering-settings", {**s, "cancellation_policy": bad}, status=422)
    assert "0" in str(err)
    t.put(f"/locations/{t.location_id}/catering-settings", {**s, "cancellation_policy": [
        {"min_hours": 24, "keep": "none"}, {"min_hours": 24, "keep": "all"}, {"min_hours": 0, "keep": "all"}]},
        status=422)
    ok_ = t.put(f"/locations/{t.location_id}/catering-settings", {**s, "cancellation_policy": [
        {"min_hours": 0, "keep": "all"}, {"min_hours": 96, "keep": "percent", "percent": 50}]})
    assert [x["min_hours"] for x in ok_["cancellation_policy"]] == [96, 0]  # sorted, longest notice first
    # a server cannot manage catering
    cater["term"].get("/catering/events", status=403)
    cater["term"].get(f"/locations/{t.location_id}/catering-settings", status=403)


def test_packages_crud(cater):
    t, lunch = cater["t"], cater["lunch"]
    assert [i["name"] for i in lunch["items"]] == ["Burger", "Garden salad"]
    pk = t.get(f"/catering/packages?restaurant_id={t.restaurant_id}")
    assert [p["name"] for p in pk] == ["Burger lunch", "Coffee box"]
    body = {k: lunch[k] for k in ("restaurant_id", "name", "description", "pricing", "price_cents", "serves",
                                  "min_quantity", "tax_category_id", "dietary_tags", "image_url", "is_active",
                                  "sort_order")}
    body["items"] = [{"product_id": i["product_id"], "name": i["name"], "quantity": i["quantity"]}
                     for i in lunch["items"]]
    t.put(f"/catering/packages/{lunch['id']}", {**body, "dietary_tags": ["spicy"]}, status=422)
    upd = t.put(f"/catering/packages/{lunch['id']}", {**body, "price_cents": 1900})
    assert upd["price_cents"] == 1900
    t.delete(f"/catering/packages/{cater['platter']['id']}")
    assert len(t.get("/catering/packages")) == 1


# ======================= the event editor =======================
def test_event_with_packages_products_and_custom_lines_is_priced_like_any_order(cater):
    m = cater["m"]
    ev = new_event(cater, lines=[
        {"kind": "package", "package_id": cater["lunch"]["id"], "quantity": 20},
        {"kind": "package", "package_id": cater["platter"]["id"], "quantity": 2},
        {"kind": "product", "product_id": m["beer"]["id"], "quantity": 12},
        {"kind": "custom", "name": "Birthday cake", "unit_price_cents": 6000, "quantity": 1,
         "notes": "Happy 50th Pat"},
    ], fulfillment="delivery", address={"line1": "200 Bay St", "city": "Toronto", "province": "ON",
                                        "postal_code": "M5J 2J5"})
    assert ev["status"] == "draft" and ev["stage"] == "draft" and ev["order_number"] >= 1
    kinds = [(ln["kind"], ln["name"], ln["quantity"], ln["line_total_cents"]) for ln in ev["lines"]]
    assert kinds == [("package", "Burger lunch", 20, 36000), ("package", "Coffee box", 2, 9000),
                     ("product", "Lager", 12, 9600), ("custom", "Birthday cake", 1, 6000)]
    lunch = ev["lines"][0]
    assert lunch["variant_name"] == "per person"
    assert lunch["components"][1] == {"product_id": None, "name": "Garden salad", "quantity": 10}
    assert ev["subtotal_cents"] == 60600 and ev["delivery_fee_cents"] == 2500
    # Ontario HST 13% on food, delivery, alcohol
    assert ev["tax_cents"] == round((60600 + 2500) * 0.13)
    assert ev["total_cents"] == 60600 + 2500 + ev["tax_cents"]
    assert ev["deposit_percent"] == 25 and ev["deposit_cents"] == round(ev["total_cents"] * 0.25)
    # delivery: ready 30 minutes before the event; balance due 3 days before
    serve = datetime.fromisoformat(ev["serve_at"])
    assert datetime.fromisoformat(ev["ready_at"]) == serve - timedelta(minutes=30)
    assert datetime.fromisoformat(ev["balance_due_at"]) == serve - timedelta(days=3)
    assert ev["dietary"] == {"counts": {"vegetarian": 3, "gluten_free": 1}, "notes": "One severe nut allergy"}
    assert ev["contact_phone"] and ev["fire_at"] is None  # not confirmed: nothing scheduled for the kitchen

    # minimums and validation
    t = cater["t"]
    t.put(f"/catering/events/{ev['id']}/lines",
          {"lines": [{"kind": "package", "package_id": cater["lunch"]["id"], "quantity": 5}]}, status=400)
    t.post("/catering/events", {"location_id": t.location_id, **details(fulfillment="delivery")}, status=422)
    t.post("/catering/events", {"location_id": t.location_id,
                                **details(dietary={"counts": {"paleo": 2}})}, status=422)
    # a discount and a custom delivery fee
    out = t.put(f"/catering/events/{ev['id']}/lines", {
        "lines": [{"kind": "package", "package_id": cater["lunch"]["id"], "quantity": 30}],
        "discount_type": "percent", "discount_value": "10", "delivery_fee_cents": 0})
    assert out["subtotal_cents"] == 54000 and out["discount_cents"] == 5400 and out["delivery_fee_cents"] == 0


def test_catering_is_listed_separately_and_hidden_from_the_pos_open_tab(cater):
    t, term = cater["t"], cater["term"]
    ev = new_event(cater)
    new_event(cater, days=20, contact_name="Robin")
    lst = t.get("/catering/events")
    assert lst["total"] == 2 and lst["items"][0]["id"] == ev["id"]  # soonest first
    assert t.get("/catering/events?q=robin")["total"] == 1
    assert t.get(f"/catering/events?q={ev['order_number']}")["items"][0]["id"] == ev["id"]
    assert term.get("/orders?status=open&exclude_channel=catering")["total"] == 0
    # the cashier can open it to take a payment (payments.take), not edit catering
    assert term.get(f"/orders/{ev['order_id']}")["channel"] == "catering"


# ======================= quote, acceptance, deposit =======================
def test_quote_link_accept_and_deposit_at_the_pos_confirms_and_schedules_the_kitchen(cater):
    t, term = cater["t"], cater["term"]
    ev = new_event(cater)
    guest = Guest()
    guest.get(f"/catering/{token_of(ev)}", status=404)  # a staff draft is private
    guest.get("/catering/not-a-real-token", status=404)
    ev = t.post(f"/catering/events/{ev['id']}/send-quote")
    assert ev["status"] == "quoted" and ev["quote_version"] == 1 and ev["quote_expires_at"]
    msgs = sql("select kind, to_address, status, body from notifications order by created_at").all()
    assert msgs[-1].kind == "catering_quote" and msgs[-1].to_address == "dana@example.com"
    assert msgs[-1].status == "skipped"  # no SMTP in tests: recorded, not sent
    assert token_of(ev) in msgs[-1].body

    page = guest.get(f"/catering/{token_of(ev)}")
    assert page["can_accept"] and not page["can_pay"] and page["store_name"] == "Maple Bistro"
    assert page["total_cents"] == ev["total_cents"] and "internal_notes" not in page and "customer_url" not in page
    pdf = guest.c.get(f"{API}/public/catering/{token_of(ev)}/document.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    guest.post(f"/catering/{token_of(ev)}/accept", {"name": "Dana Lee", "agree": False}, status=422)
    page = guest.post(f"/catering/{token_of(ev)}/accept", {"name": "Dana Lee", "agree": True})
    assert page["status"] == "accepted" and page["accepted_by"] == "Dana Lee" and page["can_pay"]
    assert page["policy"][0] == {"min_hours": 168, "keep": "none", "percent": None}

    # the policy agreed is kept even if the location changes it later
    s = _settings_body(t.get(f"/locations/{t.location_id}/catering-settings"))
    t.put(f"/locations/{t.location_id}/catering-settings", {**s, "cancellation_policy": [
        {"min_hours": 0, "keep": "all"}]})
    assert t.get(f"/catering/events/{ev['id']}")["policy"][0]["min_hours"] == 168

    # part of the deposit: still accepted; the rest: confirmed, scheduled for the kitchen
    pay_cash(term, ev["order_id"], 1000)
    assert t.get(f"/catering/events/{ev['id']}")["status"] == "accepted"
    pay_cash(term, ev["order_id"], ev["deposit_cents"] - 1000)
    ev = t.get(f"/catering/events/{ev['id']}")
    assert ev["status"] == "confirmed" and ev["deposit_paid"] and ev["balance_cents"] == ev["total_cents"] - \
        ev["deposit_cents"]
    assert datetime.fromisoformat(ev["fire_at"]) == datetime.fromisoformat(ev["ready_at"]) - timedelta(minutes=180)
    assert sql("select kind from notifications order by created_at desc limit 1").scalar() == "catering_confirmed"
    assert ev["order_status"] == "open"  # a balance remains
    actions = [a["action"] for a in t.get("/audit-logs")["items"]]
    assert {"catering.created", "catering.quote_sent", "catering.accepted", "catering.confirmed"} <= set(actions)
    staff_pdf = t.client.get(f"{API}/catering/events/{ev['id']}/invoice.pdf", headers=t.h)
    assert staff_pdf.status_code == 200 and staff_pdf.content.startswith(b"%PDF")


def test_editing_a_sent_quote_needs_a_new_version_and_expired_quotes_cannot_be_accepted(cater):
    t = cater["t"]
    ev = t.post(f"/catering/events/{new_event(cater)['id']}/send-quote")
    ev = t.put(f"/catering/events/{ev['id']}/lines",
               {"lines": [{"kind": "package", "package_id": cater["lunch"]["id"], "quantity": 25}]})
    assert ev["status"] == "draft"
    guest = Guest()
    guest.post(f"/catering/{token_of(ev)}/accept", {"name": "Dana", "agree": True}, status=409)
    ev = t.post(f"/catering/events/{ev['id']}/send-quote")
    assert ev["quote_version"] == 2
    sql("update catering_events set quote_expires_at = now() - interval '1 minute'")
    guest.post(f"/catering/{token_of(ev)}/accept", {"name": "Dana", "agree": True}, status=409)
    jobs.run_once()
    assert t.get(f"/catering/events/{ev['id']}")["status"] == "expired"
    # quote without an email cannot be sent; staff can still record an acceptance by phone
    ev2 = new_event(cater, contact_email=None)
    t.post(f"/catering/events/{ev2['id']}/send-quote", status=400)
    ev2 = t.post(f"/catering/events/{ev2['id']}/accept")
    assert ev2["status"] == "accepted" and ev2["accepted_by"].startswith("staff")


def test_no_deposit_confirms_on_acceptance_and_manager_can_confirm_without_deposit(cater):
    t = cater["t"]
    ev = new_event(cater)
    t.patch(f"/catering/events/{ev['id']}", {**details(), "deposit_percent": 0})
    ev = t.post(f"/catering/events/{ev['id']}/send-quote")
    assert ev["deposit_cents"] == 0
    page = Guest().post(f"/catering/{token_of(ev)}/accept", {"name": "Dana", "agree": True})
    assert page["status"] == "confirmed"
    ev2 = new_event(cater)
    ev2 = t.post(f"/catering/events/{ev2['id']}/confirm")
    assert ev2["status"] == "confirmed" and ev2["fire_at"] is not None and ev2["deposit_due_cents"] > 0


# ======================= kitchen and production =======================
def test_production_schedule_and_kitchen_tickets_expand_packages(cater):
    t = cater["t"]
    m = cater["m"]
    ev = new_event(cater, days=3, lines=[
        {"kind": "package", "package_id": cater["lunch"]["id"], "quantity": 20},
        {"kind": "product", "product_id": m["burger"]["id"], "quantity": 2,
         "modifiers": [{"modifier_id": m["doneness"]["modifiers"][0]["id"]}]}])
    ev = t.post(f"/catering/events/{ev['id']}/confirm")
    day = datetime.fromisoformat(ev["serve_at"]).astimezone(__import__("zoneinfo").ZoneInfo("America/Toronto"))
    prod = t.get(f"/catering/production?location_id={t.location_id}&date={day.date().isoformat()}")
    assert [e["order_number"] for e in prod["events"]] == [ev["order_number"]]
    prep = {(p["name"], p["quantity"]) for p in prod["prep"]}
    assert prep == {("Burger", 22), ("Garden salad", 10)}  # the same product adds up across lines
    assert prod["events"][0]["dietary"]["notes"] == "One severe nut allergy"

    # production time comes: the kitchen gets one ticket line per component, with the dietary notes
    sql("update orders set fire_at = now() - interval '1 minute' where channel = 'catering'")
    assert jobs.run_once()["catering_fired"] == 1
    items = sql("select ti.name, ti.quantity from kitchen_ticket_items ti order by ti.name, ti.quantity").all()
    assert [(i.name, i.quantity) for i in items] == [("Burger", 2), ("Burger", 20), ("Garden salad", 10)]
    notes = sql("select notes from orders where channel = 'catering'").scalar()
    assert "20 guests" in notes and "3 vegetarian" in notes and "nut allergy" in notes
    ev = t.get(f"/catering/events/{ev['id']}")
    assert ev["stage"] == "in_production" and ev["fire_at"] is None
    # the menu can no longer be changed
    t.put(f"/catering/events/{ev['id']}/lines", {"lines": []}, status=409)


def test_send_to_kitchen_early_needs_confirmation(cater):
    t = cater["t"]
    ev = new_event(cater)
    t.post(f"/catering/events/{ev['id']}/send-to-kitchen", status=400)
    t.post(f"/catering/events/{ev['id']}/confirm")
    ev = t.post(f"/catering/events/{ev['id']}/send-to-kitchen")
    assert ev["stage"] == "in_production"
    assert sql("select count(*) from kitchen_tickets").scalar() >= 1


def test_takeout_screen_shows_catering_in_its_own_lane(cater):
    t = cater["t"]
    ev = new_event(cater, days=0.2)
    t.post(f"/catering/events/{ev['id']}/confirm")
    t.post(f"/catering/events/{ev['id']}/send-to-kitchen")
    from app.core.db import SessionLocal, set_tenant
    from app.models import Order
    from app.modules.kitchen.service import takeout_lane

    with SessionLocal() as db:
        set_tenant(db, sql("select tenant_id from orders limit 1").scalar())
        assert takeout_lane(db.get(Order, uuid.UUID(ev["order_id"]))) == "catering"


# ======================= cancellation policy =======================
def _accepted_with_deposit(cater, days: float, *, online: FakeStripe | None = None) -> dict:
    t = cater["t"]
    ev = t.post(f"/catering/events/{new_event(cater, days=days)['id']}/send-quote")
    guest = Guest()
    guest.post(f"/catering/{token_of(ev)}/accept", {"name": "Dana", "agree": True})
    if online is None:
        pay_cash(cater["term"], ev["order_id"], ev["deposit_cents"])
    else:
        start = guest.post(f"/catering/{token_of(ev)}/pay", {"what": "deposit"})
        pi = start["client_secret"].removesuffix("_secret_test")
        online.confirm_online(pi)
        process_event(online, {"id": "evt_" + cid(), "type": "payment_intent.succeeded",
                               "data": {"object": {"id": pi}}})
    return t.get(f"/catering/events/{ev['id']}")


def test_cancel_with_plenty_of_notice_refunds_everything(cater):
    t = cater["t"]
    ev = _accepted_with_deposit(cater, days=10)
    pv = t.get(f"/catering/events/{ev['id']}/cancel-preview")
    assert pv["tier"]["keep"] == "none" and pv["keep_cents"] == 0 and pv["refund_cents"] == ev["deposit_cents"]
    assert pv["in_person_refund_cents"] == ev["deposit_cents"] and pv["online_refund_cents"] == 0
    ev = t.post(f"/catering/events/{ev['id']}/cancel", {"reason": "Event postponed"})
    # cash was paid: the charge stays at what was paid until it is refunded at the POS
    assert ev["status"] == "cancelled" and ev["kept_cents"] == 0 and ev["refund_owed_cents"] == ev["deposit_cents"]
    assert [ln["name"] for ln in ev["lines"]] == ["Cancellation charge"]
    assert ev["total_cents"] == ev["deposit_cents"]
    # refund the cash at the POS (manager approval): the order is voided
    p = ev["payments"][0]
    t.employee("Manager", "9999", first_name="Max")
    cater["term"].post(f"/payments/{p['id']}/refunds", {"client_refund_id": cid(), "amount_cents": p["amount_cents"],
                                                        "reason": "Catering cancelled", "approval": {"pin": "9999"}},
                       status=201)
    ev = t.get(f"/catering/events/{ev['id']}")
    assert ev["refund_owed_cents"] == 0 and ev["order_status"] == "voided" and ev["total_cents"] == 0


def test_cancel_inside_seven_days_keeps_the_deposit(cater):
    t = cater["t"]
    ev = _accepted_with_deposit(cater, days=5)
    ev = t.post(f"/catering/events/{ev['id']}/cancel", {"reason": "Budget cut"})
    assert ev["kept_cents"] == ev["deposit_cents"] and ev["refund_owed_cents"] == 0
    assert ev["order_status"] == "closed" and ev["total_cents"] == ev["deposit_cents"]
    assert ev["taxes"] == []  # the cancellation charge is not a supply of food (see docs: confirm with accountant)
    msg = sql("select kind, body from notifications order by created_at desc limit 1").one()
    assert msg.kind == "catering_cancelled" and "is kept" in msg.body


def test_cancel_inside_72_hours_owes_the_full_amount_and_staff_may_waive(cater):
    t = cater["t"]
    ev = _accepted_with_deposit(cater, days=2)
    pv = t.get(f"/catering/events/{ev['id']}/cancel-preview")
    assert pv["tier"]["keep"] == "all" and pv["owed_cents"] == ev["total_cents"] - ev["deposit_cents"]
    # the manager keeps only the deposit instead
    pv2 = t.get(f"/catering/events/{ev['id']}/cancel-preview?keep_cents={ev['deposit_cents']}")
    assert pv2["owed_cents"] == 0
    ev2 = t.post(f"/catering/events/{ev['id']}/cancel", {"reason": "Waived", "keep_cents": ev["deposit_cents"]})
    assert ev2["kept_cents"] == ev["deposit_cents"] and ev2["order_status"] == "closed"


def test_cancel_with_full_amount_owed_leaves_a_balance(cater):
    t = cater["t"]
    ev = _accepted_with_deposit(cater, days=1)
    ev = t.post(f"/catering/events/{ev['id']}/cancel", {"reason": "Weather"})
    assert ev["kept_cents"] == ev["total_cents"] or ev["kept_cents"] > ev["paid_cents"]
    assert ev["balance_cents"] == ev["kept_cents"] - ev["paid_cents"] and ev["order_status"] == "open"
    pay_cash(cater["term"], ev["order_id"], ev["balance_cents"])
    assert t.get(f"/catering/events/{ev['id']}")["order_status"] == "closed"


def test_decline_and_cancel_before_acceptance_keep_nothing(cater):
    t = cater["t"]
    ev = new_event(cater)
    ev = t.post(f"/catering/events/{ev['id']}/decline", {"reason": "Fully booked"})
    assert ev["status"] == "declined" and ev["order_status"] == "voided"
    ev2 = t.post(f"/catering/events/{new_event(cater)['id']}/send-quote")
    page = Guest().post(f"/catering/{token_of(ev2)}/cancel", {"reason": "Found another caterer"})
    assert page["status"] == "declined" and not page["can_cancel"]


def test_online_deposit_and_customer_cancellation_refunds_the_card(cater):
    fake = FakeStripe()
    set_provider(fake)
    t = cater["t"]
    acct = t.post(f"/restaurants/{t.restaurant_id}/merchant-account", status=201)
    fake.complete_onboarding(acct["provider_account_id"])
    t.post(f"/restaurants/{t.restaurant_id}/merchant-account/sync")
    get_settings().stripe_publishable_key = "pk_test_123"

    ev = t.post(f"/catering/events/{new_event(cater, days=10)['id']}/send-quote")
    guest = Guest()
    assert guest.get(f"/catering/{token_of(ev)}")["pay_online"] is True
    guest.post(f"/catering/{token_of(ev)}/pay", {"what": "deposit"}, status=409)  # accept first
    guest.post(f"/catering/{token_of(ev)}/accept", {"name": "Dana", "agree": True})
    start = guest.post(f"/catering/{token_of(ev)}/pay", {"what": "deposit"})
    assert start["amount_cents"] == ev["deposit_cents"]
    again = guest.post(f"/catering/{token_of(ev)}/pay", {"what": "deposit"})  # a retry resumes the same payment
    assert again["client_secret"] == start["client_secret"]
    pi = start["client_secret"].removesuffix("_secret_test")
    fake.confirm_online(pi)
    process_event(fake, {"id": "evt_" + cid(), "type": "payment_intent.succeeded", "data": {"object": {"id": pi}}})
    ev = t.get(f"/catering/events/{ev['id']}")
    assert ev["status"] == "confirmed" and ev["payments"][0]["method"] == "card_online"

    # the customer cancels 10 days out: the card is refunded automatically and the order voided
    pv = guest.get(f"/catering/{token_of(ev)}/cancel-preview")
    assert pv["online_refund_cents"] == ev["deposit_cents"] and pv["in_person_refund_cents"] == 0
    page = guest.post(f"/catering/{token_of(ev)}/cancel", {"reason": "Plans changed"})
    assert page["status"] == "cancelled"
    ev = t.get(f"/catering/events/{ev['id']}")
    assert ev["payments"][0]["refunded_cents"] == ev["deposit_cents"]
    assert ev["order_status"] == "voided" and ev["refund_owed_cents"] == 0
    assert fake.refunds_by_intent[pi] == ev["deposit_cents"]


def test_balance_reminder_is_sent_once(cater):
    ev = _accepted_with_deposit(cater, days=4)
    assert ev["status"] == "confirmed"
    jobs.run_once()  # balance due 3 days before: within 2 days now -> reminder
    kinds = [r.kind for r in sql("select kind from notifications order by created_at").all()]
    assert kinds.count("catering_reminder") == 1
    jobs.run_once()
    kinds = [r.kind for r in sql("select kind from notifications order by created_at").all()]
    assert kinds.count("catering_reminder") == 1


# ======================= customer requests =======================
def test_customer_request_form(cater):
    t = cater["t"]
    sf = t.get(f"/locations/{t.location_id}/storefront")  # gives the location a public address
    slug = sf["slug"]
    s = _settings_body(t.get(f"/locations/{t.location_id}/catering-settings"))
    t.put(f"/locations/{t.location_id}/catering-settings", {**s, "notify_email": "events@maple.example"})
    guest = Guest()
    info = guest.get(f"/stores/{slug}/catering")
    assert [p["name"] for p in info["packages"]] == ["Burger lunch", "Coffee box"]
    assert info["packages"][1]["includes"] == ["1 × Coffee (96 oz)"] and info["min_guests"] == 10
    body = {**details(days=10), "client_request_id": cid(), "message": "Budget around $500",
            "packages": [{"package_id": cater["lunch"]["id"], "quantity": 20}]}
    guest.post(f"/stores/{slug}/catering/requests", {**body, "guest_count": 4}, status=400)  # below minimum
    guest.post(f"/stores/{slug}/catering/requests", {**body, **details(days=1)}, status=400)  # too soon (48h)
    guest.post(f"/stores/{slug}/catering/requests", {**body, "contact_email": None}, status=422)
    out = guest.post(f"/stores/{slug}/catering/requests", body, status=201)
    again = guest.post(f"/stores/{slug}/catering/requests", body)  # retried submit: same request
    assert again["order_number"] == out["order_number"]
    page = guest.get(f"/catering/{out['token']}")
    assert page["status"] == "draft" and not page["can_accept"] and "Budget around $500" in page["event_instructions"]
    lst = t.get("/catering/events?view=requests")
    assert lst["total"] == 1 and lst["items"][0]["source"] == "online"
    kinds = sorted(r.kind for r in sql("select kind from notifications").all())
    assert kinds == ["catering_new_request", "catering_request"]
    # requests closed / catering off
    t.put(f"/locations/{t.location_id}/catering-settings", {**s, "accept_requests": False})
    guest.post(f"/stores/{slug}/catering/requests", {**body, "client_request_id": cid()}, status=409)
    t.put(f"/locations/{t.location_id}/catering-settings", {**s, "enabled": False})
    guest.get(f"/stores/{slug}/catering", status=404)


def test_other_tenants_cannot_see_catering(cater, client):
    ev = new_event(cater)
    other = Tenant(client)
    other.get(f"/catering/events/{ev['id']}", status=404)
    assert other.get("/catering/events")["total"] == 0
    assert other.get("/catering/packages") == []


def test_pos_lists_catering_to_collect_payments(cater):
    t, term = cater["t"], cater["term"]
    ev = new_event(cater)
    assert term.get("/pos/catering") == []  # drafts are not payable yet
    t.post(f"/catering/events/{ev['id']}/accept")
    rows = term.get("/pos/catering")
    assert len(rows) == 1 and rows[0]["deposit_due_cents"] == rows[0]["deposit_cents"] > 0
    t.get("/pos/catering", status=403)  # terminals only


def test_quote_page_syncs_an_online_payment_without_a_webhook(cater):
    fake = FakeStripe()
    set_provider(fake)
    t = cater["t"]
    acct = t.post(f"/restaurants/{t.restaurant_id}/merchant-account", status=201)
    fake.complete_onboarding(acct["provider_account_id"])
    t.post(f"/restaurants/{t.restaurant_id}/merchant-account/sync")
    get_settings().stripe_publishable_key = "pk_test_123"
    ev = t.post(f"/catering/events/{new_event(cater)['id']}/send-quote")
    guest = Guest()
    guest.post(f"/catering/{token_of(ev)}/accept", {"name": "Dana", "agree": True})
    start = guest.post(f"/catering/{token_of(ev)}/pay", {"what": "deposit"})
    fake.confirm_online(start["client_secret"].removesuffix("_secret_test"))
    page = guest.get(f"/catering/{token_of(ev)}")  # no webhook: the page asks Stripe
    assert page["status"] == "confirmed" and page["paid_cents"] == ev["deposit_cents"]
