"""Phase 8a.1: beta tester invites (invite-only sign-up) and feedback from the restaurant apps."""
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from app.core.config import get_settings
from tests.conftest import API, Tenant, new_client, ok, owner_engine
from tests.test_platform_8a import Staff, error

SIGNUP = {"company_name": "Lakeside Eats Inc.", "restaurant_name": "Lakeside", "owner_first_name": "Bea",
          "owner_last_name": "Tester", "password": "beta-password-123", "location_name": "Main", "province": "BC"}


@pytest.fixture
def staff() -> Staff:
    return Staff("beta-ops@tablyx.example")


@pytest.fixture
def invite_only(monkeypatch):
    monkeypatch.setattr(get_settings(), "signup_mode", "invite")


def sign_up(email: str, invite: str | None = None, status: int = 201) -> dict:
    return ok(new_client().post(f"{API}/auth/register", json=SIGNUP | {"email": email, "invite": invite}), status)


def in_days(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def test_sign_up_needs_an_invite_and_each_invite_works_once(staff: Staff, invite_only):
    assert ok(new_client().get(f"{API}/auth/signup")) == {"mode": "invite"}
    assert error(sign_up("nobody@example.com", status=403)) == "invite_required"
    inv = staff.post("/platform/invites", {"plan_code": "group", "free_until": in_days(90), "note": "Patio pilot"},
                     201)
    assert inv["status"] == "pending" and len(inv["token"]) >= 32
    # the sign-up page reads what the invite gives
    seen = ok(new_client().get(f"{API}/auth/invites/{inv['token']}"))
    assert seen["plan_name"] == "Group" and seen["free_until"] == in_days(90) and seen["email"] is None

    tok = sign_up("bea@example.com", inv["token"])
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    c = new_client()
    me = ok(c.get(f"{API}/auth/me", headers=h))
    assert me["plan_code"] == "group" and me["beta_until"] == in_days(90)
    assert ok(c.get(f"{API}/subscription", headers=h))["beta_until"] == in_days(90)

    # used: it cannot be used again, nor read
    assert error(sign_up("second@example.com", inv["token"], 404)) == "invite_invalid"
    ok(new_client().get(f"{API}/auth/invites/{inv['token']}"), 404)
    rows = staff.get("/platform/invites")
    used = next(r for r in rows if r["id"] == inv["id"])
    assert used["status"] == "used" and used["used_tenant_name"] == "Lakeside Eats Inc." and "token" not in used
    # the tenant shows as a beta tester in the portal
    t = next(r for r in staff.get("/platform/tenants", params={"beta": True}) if r["id"] == used["used_tenant_id"])
    assert t["beta_until"] == in_days(90)
    actions = [a["action"] for a in staff.get("/platform/audit", params={"tenant_id": t["id"]})]
    assert "platform.invite_used" in actions


def test_invite_tied_to_an_email_expired_or_revoked(staff: Staff, invite_only):
    inv = staff.post("/platform/invites", {"email": "Chef@Example.com", "plan_code": "growth",
                                           "free_until": in_days(30)}, 201)
    assert ok(new_client().get(f"{API}/auth/invites/{inv['token']}"))["email"] == "chef@example.com"
    assert error(sign_up("someone-else@example.com", inv["token"], 403)) == "invite_email_mismatch"
    tok = sign_up("CHEF@example.com", inv["token"])
    assert ok(new_client().get(f"{API}/auth/me", headers={"Authorization": f"Bearer {tok['access_token']}"}))[
        "plan_code"] == "growth"

    # withdrawn: refused, and it cannot be withdrawn twice
    gone = staff.post("/platform/invites", {"free_until": in_days(30)}, 201)
    staff.post(f"/platform/invites/{gone['id']}/revoke", {"reason": "x"}, 422)
    assert staff.post(f"/platform/invites/{gone['id']}/revoke", {"reason": "Sent to the wrong person"})[
        "status"] == "revoked"
    assert error(staff.post(f"/platform/invites/{gone['id']}/revoke", {"reason": "again please"}, 400)) == \
        "invite_not_pending"
    assert error(sign_up("late@example.com", gone["token"], 404)) == "invite_invalid"

    # expired
    old = staff.post("/platform/invites", {"free_until": in_days(30), "valid_days": 1}, 201)
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE beta_invites SET expires_at = :t WHERE id = :i"),
                     {"t": datetime.now(UTC) - timedelta(minutes=1), "i": old["id"]})
    assert [r["status"] for r in staff.get("/platform/invites", params={"status": "expired"})] == ["expired"]
    sign_up("expired@example.com", old["token"], 404)
    # a free period must be in the future; an unknown plan is refused
    staff.post("/platform/invites", {"free_until": in_days(0)}, 422)
    assert error(staff.post("/platform/invites", {"free_until": in_days(9), "plan_code": "nope"}, 400)) == \
        "plan_unavailable"


def test_failed_sign_up_leaves_the_invite_unused(staff: Staff, tenant: Tenant, invite_only):
    inv = staff.post("/platform/invites", {"free_until": in_days(30)}, 201)
    assert error(sign_up(tenant.email, inv["token"], 409)) == "email_taken"  # that owner already exists
    sign_up("fresh@example.com", inv["token"])


def test_open_sign_up_still_works_and_is_not_beta(tenant: Tenant):
    assert ok(new_client().get(f"{API}/auth/signup")) == {"mode": "open"}
    me = tenant.get("/auth/me")
    assert me["beta_until"] is None


def test_invite_permissions(tenant: Tenant):
    support = Staff("support-beta@tablyx.example", role="support")
    billing = Staff("billing-beta@tablyx.example", role="billing")
    support.post("/platform/invites", {"free_until": in_days(30)}, 201)
    billing.post("/platform/invites", {"free_until": in_days(30)}, 403)
    billing.get("/platform/invites", 403)
    ok(tenant.client.get(f"{API}/platform/invites", headers=tenant.h), 401)


def test_beta_dates_from_the_portal(staff: Staff, tenant: Tenant):
    tid = tenant.me["tenant_id"]
    d = staff.post(f"/platform/tenants/{tid}/beta", {"beta_until": in_days(5), "reason": "Joined the beta"})
    assert d["beta_until"] == in_days(5)
    row = next(r for r in staff.get("/platform/tenants") if r["id"] == tid)
    assert "beta_ending" in row["flags"]
    assert staff.get("/platform/overview")["beta"] >= 1
    d = staff.post(f"/platform/tenants/{tid}/beta", {"beta_until": None, "reason": "Beta over, on Growth now"})
    assert d["beta_until"] is None and tenant.get("/auth/me")["beta_until"] is None
    support = Staff("support-beta2@tablyx.example", role="support")
    support.post(f"/platform/tenants/{tid}/beta", {"beta_until": in_days(5), "reason": "not allowed"}, 403)


def test_feedback_reaches_the_portal_only(staff: Staff, tenant: Tenant):
    other = Tenant(new_client())
    f = tenant.post("/feedback", {"message": "The split bill screen is hard to find", "page": "/pos/order/1"}, 201)
    other.post("/feedback", {"message": "Love the kitchen screen"}, 201)
    tenant.post("/feedback", {"message": "no"}, 422)  # too short

    tid = tenant.me["tenant_id"]
    d = staff.get(f"/platform/tenants/{tid}")
    assert [x["message"] for x in d["feedback"]] == ["The split bill screen is hard to find"]  # this tenant's only
    assert d["feedback"][0]["app"] == "admin" and d["feedback"][0]["author_name"] == "Olive Owner"
    inbox = staff.get("/platform/feedback", params={"open": True})
    assert {x["tenant_name"] for x in inbox} >= {"Maple Group Inc."} and len(inbox) == 2
    assert staff.get("/platform/overview")["open_feedback"] == 2

    done = staff.post(f"/platform/tenants/{tid}/feedback/{f['id']}/handled")
    assert done["handled_at"] and done["handled_by_name"] == "Pat Platform"
    assert len(staff.get("/platform/feedback", params={"open": True})) == 1
    assert len(staff.get("/platform/feedback")) == 2
    # another tenant's id is not found through this tenant
    staff.post(f"/platform/tenants/{other.me['tenant_id']}/feedback/{f['id']}/handled", status=404)


def test_feedback_is_rate_limited(tenant: Tenant):
    for i in range(10):
        tenant.post("/feedback", {"message": f"note number {i}"}, 201)
    assert tenant.post("/feedback", {"message": "one too many"}, 429)["error"]["code"]


def test_feedback_from_the_pos(staff: Staff, tenant: Tenant):
    tenant.employee("Server", "2468", first_name="Ava")
    till = tenant.terminal()
    till.login("2468")
    till.post("/feedback", {"message": "Tip screen is too small", "page": "/pos"}, 201)
    d = staff.get(f"/platform/tenants/{tenant.me['tenant_id']}")
    assert d["feedback"][0]["app"] == "pos" and d["feedback"][0]["author_name"].startswith("Ava")
