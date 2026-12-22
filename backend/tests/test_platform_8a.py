"""Phase 8a: platform staff sign-in, tenant management, plans, entitlements and limits."""
import os
import time

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from app.modules.platform import totp
from scripts.create_platform_admin import create as create_platform_user
from tests.conftest import API, Tenant, new_client, ok

PASSWORD = "platform-pass-1234"


class Staff:
    """A signed-in platform staff member (with two-step sign-in set up)."""

    def __init__(self, email: str, role: str = "owner", name: str = "Pat Platform"):
        create_platform_user(email, name, role, PASSWORD)
        self.c = new_client()
        self.email = email
        start = ok(self.c.post(f"{API}/platform/auth/login", json={"email": email, "password": PASSWORD}))
        assert start["status"] == "setup_required" and start["qr_image"].startswith("data:image/svg+xml")
        self.secret = start["secret"]
        self.setup_at = time.time()
        self.setup_code = totp.code_at(self.secret, self.setup_at)
        done = ok(self.c.post(f"{API}/platform/auth/setup",
                              json={"challenge_token": start["challenge_token"], "code": self.setup_code}))
        self.recovery = done["recovery_codes"]
        self.h = {"Authorization": f"Bearer {done['access_token']}"}

    def get(self, path, status=200, **kw):
        return ok(self.c.get(API + path, headers=self.h, **kw), status)

    def post(self, path, json=None, status=200):
        return ok(self.c.post(API + path, json=json, headers=self.h), status)

    def put(self, path, json, status=200):
        return ok(self.c.put(API + path, json=json, headers=self.h), status)

    def patch(self, path, json, status=200):
        return ok(self.c.patch(API + path, json=json, headers=self.h), status)


@pytest.fixture
def staff() -> Staff:
    return Staff("ops@tablyx.example")


def error(resp: dict) -> str:
    return resp["error"]["code"]


# ======================= platform sign-in =======================
def test_sign_in_needs_password_and_authenticator_code(staff: Staff):
    assert len(staff.recovery) == 10
    me = staff.get("/platform/auth/me")
    assert me["role"] == "owner" and "tenants.status" in me["permissions"]

    c = new_client()
    assert error(ok(c.post(f"{API}/platform/auth/login", json={"email": staff.email, "password": "wrong-pass"}),
                    401)) == "invalid_credentials"
    start = ok(c.post(f"{API}/platform/auth/login", json={"email": staff.email, "password": PASSWORD}))
    assert start["status"] == "code_required" and start.get("secret") is None
    ch = start["challenge_token"]
    # the code used at setup cannot be used again; a wrong code is refused
    # (the setup code itself, not "the current code": the 30-second step may have moved on since setup)
    ok(c.post(f"{API}/platform/auth/verify", json={"challenge_token": ch, "code": staff.setup_code}), 401)
    ok(c.post(f"{API}/platform/auth/verify", json={"challenge_token": ch, "code": "000000"}), 401)
    nxt = totp.code_at(staff.secret, staff.setup_at + totp.STEP)  # the step after setup: within the drift window
    tok = ok(c.post(f"{API}/platform/auth/verify", json={"challenge_token": ch, "code": nxt}))
    assert tok["scope"] == "platform"

    # a recovery code works once
    ch = ok(c.post(f"{API}/platform/auth/login", json={"email": staff.email, "password": PASSWORD}))["challenge_token"]
    ok(c.post(f"{API}/platform/auth/recover", json={"challenge_token": ch, "code": staff.recovery[0]}))
    ch = ok(c.post(f"{API}/platform/auth/login", json={"email": staff.email, "password": PASSWORD}))["challenge_token"]
    ok(c.post(f"{API}/platform/auth/recover", json={"challenge_token": ch, "code": staff.recovery[0]}), 401)
    # a challenge is not a session
    ok(c.get(f"{API}/platform/auth/me", headers={"Authorization": f"Bearer {ch}"}), 401)


def test_platform_and_restaurant_tokens_never_cross(staff: Staff, tenant: Tenant):
    ok(tenant.client.get(f"{API}/platform/tenants", headers=tenant.h), 401)
    ok(staff.c.get(f"{API}/auth/me", headers=staff.h), 401)
    ok(staff.c.get(f"{API}/locations", headers=staff.h), 401)


def test_sign_out_and_password_change_end_every_session(staff: Staff):
    old = dict(staff.h)
    staff.post("/platform/auth/password", {"current_password": PASSWORD, "new_password": "another-pass-5678"}, 204)
    ok(staff.c.get(f"{API}/platform/auth/me", headers=old), 401)


def test_repeated_failures_lock_the_account():
    create_platform_user("lock@tablyx.example", "Lee", "support", PASSWORD)
    c = new_client()
    for _ in range(5):
        ok(c.post(f"{API}/platform/auth/login", json={"email": "lock@tablyx.example", "password": "nope-nope"}), 401)
    r = ok(c.post(f"{API}/platform/auth/login", json={"email": "lock@tablyx.example", "password": PASSWORD}), 401)
    assert error(r) == "account_locked"


# ======================= tenants =======================
def test_tenant_list_detail_and_viewing_is_audited(staff: Staff, tenant: Tenant):
    rows = staff.get("/platform/tenants")
    assert len(rows) == 1
    row = rows[0]
    assert row["plan_code"] == "group" and row["owner_email"] == tenant.email
    assert row["usage"]["locations"] == {"used": 1, "allowed": None}
    assert row["usage"]["devices"] == {"used": 0, "allowed": 15}  # 15 per location on Group
    assert staff.get("/platform/tenants", params={"q": "maple"}) and not staff.get("/platform/tenants",
                                                                                     params={"q": "zzz"})
    d = staff.get(f"/platform/tenants/{row['id']}")
    assert d["plan"]["code"] == "group" and d["owner"]["email"] == tenant.email
    assert [loc["name"] for loc in d["locations"]] == ["Downtown"]
    assert any(a["action"] == "platform.tenant_viewed" for a in staff.get("/platform/audit"))
    ov = staff.get("/platform/overview")
    assert ov["tenants"] == 1 and ov["by_plan"]["group"] == 1


def test_downgrade_keeps_everything_and_blocks_adding_more(staff: Staff, tenant: Tenant):
    tid = staff.get("/platform/tenants")[0]["id"]
    tenant.post("/locations", {"restaurant_id": tenant.restaurant_id, "name": "Uptown", "province": "ON"}, 201)
    staff.post(f"/platform/tenants/{tid}/plan", {"plan_code": "starter", "reason": "x"}, 422)  # reason required
    out = staff.post(f"/platform/tenants/{tid}/plan", {"plan_code": "starter", "reason": "Customer downgraded"})
    assert [x["kind"] for x in out["over_limits"]] == ["locations"]
    # both locations keep working; a third is refused with an upgrade prompt
    assert len(tenant.get("/locations")) == 2
    r = tenant.post("/locations", {"restaurant_id": tenant.restaurant_id, "name": "West", "province": "ON"}, 403)
    assert error(r) == "plan_limit" and r["error"]["details"] == {"kind": "locations", "used": 2, "allowed": 1,
                                                                  "plan": "starter"}
    # reopening a closed location counts like a new one
    uptown = next(loc for loc in tenant.get("/locations") if loc["name"] == "Uptown")
    tenant.patch(f"/locations/{uptown['id']}", {"is_active": False})
    tenant.patch(f"/locations/{uptown['id']}", {"is_active": True}, 403)
    # an override lifts the limit until it is ended
    d = staff.post(f"/platform/tenants/{tid}/overrides",
                   {"kind": "locations", "amount": 1, "reason": "Second site opening, upgrading at renewal"}, 201)
    assert d["limits"][0] == {"kind": "locations", "label": "locations", "used": 1, "allowed": 2}
    assert d["audit"][0]["action"] == "platform.override_added"  # the response already lists the change
    tenant.patch(f"/locations/{uptown['id']}", {"is_active": True})
    oid = d["overrides"][0]["id"]
    d = staff.post(f"/platform/tenants/{tid}/overrides/{oid}/end", {"reason": "Customer upgraded instead"})
    assert not d["overrides"][0]["active"]
    assert d["limits"][0]["allowed"] == 1  # the response already reflects the ended override
    sub = tenant.get("/subscription")
    assert sub["plan"]["code"] == "starter" and sub["limits"][0]["allowed"] == 1 and sub["limits"][0]["used"] == 2
    actions = [a["action"] for a in staff.get("/platform/audit", params={"tenant_id": tid})]
    assert {"platform.plan_changed", "platform.override_added", "platform.override_ended"} <= set(actions)


def test_staff_and_device_limits(staff: Staff, tenant: Tenant):
    tid = staff.get("/platform/tenants")[0]["id"]
    plan = next(p for p in staff.get("/platform/plans")["plans"] if p["code"] == "starter")
    staff.put("/platform/plans/starter", {**{k: plan[k] for k in plan if k not in ("code", "tenants")},
                                          "max_staff": 2, "max_devices": 1})
    staff.post(f"/platform/tenants/{tid}/plan", {"plan_code": "starter", "reason": "Testing limits"})
    sam = tenant.employee("Server", "1234")  # owner + Sam = 2
    r = tenant.post("/employees", {"first_name": "Ava", "role_id": tenant.roles["Server"], "pin": "2345",
                                   "location_ids": [tenant.location_id]}, 403)
    assert error(r) == "plan_limit" and r["error"]["details"]["kind"] == "staff"
    tenant.patch(f"/employees/{sam['id']}", {"is_active": False})
    tenant.employee("Server", "2345", first_name="Ava")  # room again
    tenant.patch(f"/employees/{sam['id']}", {"is_active": True}, 403)  # rehiring counts
    tenant.terminal()
    c = new_client()
    r = ok(c.post(f"{API}/devices/register", headers=tenant.h,
                  json={"name": "Till 2", "location_id": tenant.location_id, "capabilities": {"category": "tablet"}}),
           403)
    assert error(r) == "plan_limit" and r["error"]["details"]["kind"] == "devices"


def test_features_outside_the_plan_are_hidden_and_refused(staff: Staff, tenant: Tenant):
    tid = staff.get("/platform/tenants")[0]["id"]
    sf = tenant.get(f"/locations/{tenant.location_id}/storefront")
    body = {k: sf[k] for k in sf if k not in ("location_id", "public_url", "online_payments_ready",
                                               "email_configured", "sms_configured", "updated_at")}
    tenant.put(f"/locations/{tenant.location_id}/storefront", {**body, "enabled": True})
    ok(tenant.client.get(f"{API}/public/stores/{sf['slug']}"))

    staff.post(f"/platform/tenants/{tid}/plan", {"plan_code": "starter", "reason": "Downgrade"})
    me = tenant.get("/auth/me")
    assert me["plan_code"] == "starter" and me["features"] == []
    assert "online.manage" not in me["permissions"] and "roles.manage" not in me["permissions"]
    assert error(tenant.get("/promo-codes", status=403)) == "feature_not_in_plan"
    assert error(tenant.get("/analytics/insights", status=403)) == "feature_not_in_plan"
    assert error(tenant.get("/analytics/alert-rules", status=403)) == "feature_not_in_plan"
    assert error(tenant.post("/roles", {"name": "Host", "permissions": ["pos.access"]}, 403)) == "feature_not_in_plan"
    ok(tenant.client.get(f"{API}/public/stores/{sf['slug']}"), 404)  # customers can no longer order online
    tenant.employee("Manager", "4321", first_name="Mia")  # the owner can still hire a manager (no escalation error)
    tenant.get("/analytics/sales", params={"location_id": tenant.location_id, "period": "today"})  # core reports stay

    # a feature override switches one feature back on
    staff.post(f"/platform/tenants/{tid}/overrides",
               {"kind": "feature", "feature": "online_ordering", "reason": "Pilot of online ordering"}, 201)
    assert tenant.get("/auth/me")["features"] == ["online_ordering"]
    tenant.get("/promo-codes")
    ok(tenant.client.get(f"{API}/public/stores/{sf['slug']}"))


def test_suspend_and_reactivate(staff: Staff, tenant: Tenant):
    tid = staff.get("/platform/tenants")[0]["id"]
    term = tenant.terminal()
    tenant.employee("Server", "1234")
    term.login("1234")
    d = staff.post(f"/platform/tenants/{tid}/suspend", {"reason": "Chargeback fraud investigation"})
    assert d["status"] == "suspended" and d["suspension_reason"] == "Chargeback fraud investigation"
    assert error(tenant.get("/auth/me", status=403)) == "tenant_suspended"
    term.get("/orders", status=403)
    ok(tenant.client.post(f"{API}/auth/login", json={"email": tenant.email, "password": tenant.password}), 403)
    staff.post(f"/platform/tenants/{tid}/suspend", {"reason": "Again please"}, 400)
    d = staff.post(f"/platform/tenants/{tid}/reactivate", {"reason": "Investigation closed"})
    assert d["status"] == "trial" and d["suspended_at"] is None  # back to the status it had
    tenant.get("/auth/me")
    reasons = {a["action"]: a["reason"] for a in staff.get("/platform/audit", params={"tenant_id": tid})}
    assert reasons["platform.tenant_suspended"] == "Chargeback fraud investigation"
    assert reasons["platform.tenant_reactivated"] == "Investigation closed"


def test_platform_roles(staff: Staff, tenant: Tenant):
    tid = staff.get("/platform/tenants")[0]["id"]
    support = Staff("help@tablyx.example", role="support", name="Sky Support")
    billing = Staff("bill@tablyx.example", role="billing", name="Bo Billing")
    support.get(f"/platform/tenants/{tid}")
    assert support.get(f"/platform/tenants/{tid}")["audit"] is None  # the audit log is for owners
    support.post(f"/platform/tenants/{tid}/notes", {"body": "Called about printer setup"}, 201)
    support.post(f"/platform/tenants/{tid}/plan", {"plan_code": "starter", "reason": "Not allowed"}, 403)
    support.post(f"/platform/tenants/{tid}/suspend", {"reason": "Not allowed"}, 403)
    support.get("/platform/audit", status=403)
    support.get("/platform/staff", status=403)
    billing.post(f"/platform/tenants/{tid}/plan", {"plan_code": "growth", "reason": "Customer asked"})
    billing.post(f"/platform/tenants/{tid}/suspend", {"reason": "Not allowed"}, 403)
    notes = staff.get(f"/platform/tenants/{tid}")["notes"]
    assert notes[0]["author_name"] == "Sky Support"


def test_platform_staff_management(staff: Staff):
    me = staff.get("/platform/auth/me")
    u = staff.post("/platform/staff", {"email": "new@tablyx.example", "name": "Nia", "role": "support",
                                       "password": "nia-password-123"}, 201)
    assert not u["two_step"]
    staff.post("/platform/staff", {"email": "NEW@tablyx.example", "name": "Dup", "role": "support",
                                   "password": "nia-password-123"}, 409)
    staff.patch(f"/platform/staff/{me['id']}", {"is_active": False}, 400)  # not yourself
    staff.patch(f"/platform/staff/{me['id']}", {"role": "support"}, 400)
    nia = Staff.__new__(Staff)
    c = new_client()
    start = ok(c.post(f"{API}/platform/auth/login",
                      json={"email": "new@tablyx.example", "password": "nia-password-123"}))
    assert start["status"] == "setup_required"
    tok = ok(c.post(f"{API}/platform/auth/setup",
                    json={"challenge_token": start["challenge_token"], "code": totp.code_at(start["secret"])}))
    nia.c, nia.h = c, {"Authorization": f"Bearer {tok['access_token']}"}
    nia.get("/platform/tenants")
    out = staff.post(f"/platform/staff/{u['id']}/reset-two-step", {"reason": "Lost phone"})
    assert not out["two_step"]
    nia.get("/platform/tenants", status=401)  # the reset ends the session
    staff.patch(f"/platform/staff/{u['id']}", {"is_active": False})
    ok(c.post(f"{API}/platform/auth/login", json={"email": "new@tablyx.example", "password": "nia-password-123"}), 401)


def test_onboarding_a_restaurant(staff: Staff, client):
    out = staff.post("/platform/tenants", {
        "company_name": "Harbour Eats Ltd.", "restaurant_name": "Harbour Eats", "owner_first_name": "Hana",
        "email": "hana@harbour.example", "location_name": "Pier 4", "province": "NS", "city": "Halifax",
        "timezone": "America/Halifax", "plan_code": "starter", "reason": "Signed contract #1042"}, 201)
    assert len(out["temporary_password"]) >= 12
    tok = ok(client.post(f"{API}/auth/login", json={"email": "hana@harbour.example",
                                                     "password": out["temporary_password"]}))
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    me = ok(client.get(f"{API}/auth/me", headers=h))
    assert me["plan_code"] == "starter" and me["tenant_name"] == "Harbour Eats Ltd."
    staff.post("/platform/tenants", {
        "company_name": "Dup", "restaurant_name": "Dup", "owner_first_name": "D", "email": "hana@harbour.example",
        "location_name": "X", "province": "NS", "plan_code": "starter", "reason": "Duplicate check"}, 409)


def test_plan_catalogue(staff: Staff, tenant: Tenant):
    plans = staff.get("/platform/plans")
    assert [p["code"] for p in plans["plans"]] == ["solo", "starter", "growth", "group"]
    assert {f["code"] for f in plans["features"]} == {"online_ordering", "catering", "advanced_analytics",
                                                      "multi_location", "custom_roles"}
    staff.post("/platform/plans", {"code": "enterprise", "name": "Enterprise", "price_cents": 99900,
                                   "features": ["catering", "bogus"]}, 422)
    p = staff.post("/platform/plans", {"code": "enterprise", "name": "Enterprise", "price_cents": 99900,
                                       "features": ["custom_roles", "catering"]}, 201)
    assert p["features"] == ["catering", "custom_roles"]
    staff.put("/platform/plans/enterprise", {**{k: p[k] for k in p if k not in ("code", "tenants")},
                                             "is_active": False})
    tid = staff.get("/platform/tenants")[0]["id"]
    r = staff.post(f"/platform/tenants/{tid}/plan", {"plan_code": "enterprise", "reason": "Retired plan"}, 400)
    assert error(r) == "plan_unavailable"
    assert any(a["action"] == "platform.plan_updated" for a in staff.get("/platform/audit"))
    assert [p["code"] for p in tenant.get("/subscription")["plans"]] == ["solo", "starter", "growth", "group"]


def test_new_signups_start_on_the_signup_plan(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "signup_plan", "growth")
    t = Tenant(client)
    me = t.get("/auth/me")
    assert me["plan_code"] == "growth"
    assert set(me["features"]) == {"online_ordering", "catering", "advanced_analytics"}
    assert "analytics.compare" not in me["permissions"]


def test_platform_audit_log_is_append_only(staff: Staff):
    eng = create_engine(os.environ["POS_DATABASE_URL"])  # the runtime role
    with eng.connect() as c:
        with pytest.raises(ProgrammingError):
            c.execute(text("UPDATE platform_audit_log SET reason = 'x'"))
    with eng.connect() as c:
        with pytest.raises(ProgrammingError):
            c.execute(text("DELETE FROM platform_audit_log"))
    eng.dispose()
