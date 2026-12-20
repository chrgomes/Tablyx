"""Phase 8c: nightly usage counts, platform reports with CSV exports, and support access (the restaurant's time-limited
grant; support reads under the tenant's row-level security and every write is refused; every view is audited)."""
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import SessionLocal, set_read_only, set_tenant
from app.core.security import create_jwt
from app.main import app
from app.models import TenantNote
from app.modules.platform import usage
from tests.conftest import API, Tenant, new_client, ok, owner_engine
from tests.test_customers import burger
from tests.test_platform_8a import Staff, error


def sql(q: str, **params):
    with owner_engine.begin() as c:
        return c.execute(text(q), params)


class Support:
    """A support session in a tenant's account, as the portal hands it to the admin app."""

    def __init__(self, staff: Staff, tenant: Tenant):
        out = staff.post(f"/platform/support/{tenant.me['tenant_id']}/session")
        self.token, self.expires_at, self.grant = out["token"], out["expires_at"], out["grant"]
        self.c = new_client()
        self.h = {"Authorization": f"Bearer {self.token}"}

    def get(self, path, status=200, **kw):
        return ok(self.c.get(API + path, headers=self.h, **kw), status)

    def send(self, method: str, path: str, json=None, status=403):
        return ok(self.c.request(method, API + path, json=json, headers=self.h), status)


@pytest.fixture
def helpdesk() -> Staff:
    return Staff("help@tablyx.example", role="support", name="Hana Helpdesk")


def grant(t: Tenant, hours: int = 24, note: str | None = "Menu import question", status: int = 201) -> dict:
    return t.post("/support-access", {"hours": hours, "note": note}, status)


# ======================= grants =======================
def test_without_a_grant_support_sees_only_platform_facts(tenant: Tenant, helpdesk: Staff):
    tid = tenant.me["tenant_id"]
    r = helpdesk.post(f"/platform/support/{tid}/session", status=403)
    assert error(r) == "no_support_grant"
    d = helpdesk.get(f"/platform/tenants/{tid}")  # name, plan, status, usage, invoices, notes
    assert d["name"] == "Maple Group Inc." and d["support_grant"] is None and "usage_history" in d
    # a support token can't be made up: it needs the server's key, and a real grant
    assert "support.grant" in tenant.me["permissions"]


def test_owner_grants_ends_and_replaces_access(tenant: Tenant):
    first = grant(tenant, 1, note=None)
    assert first["active"] and first["hours"] == 1 and first["granted_by_name"] == "Olive Owner"
    second = grant(tenant, 72, note="  Printer setup  ")
    assert second["note"] == "Printer setup"
    page = tenant.get("/support-access")
    assert page["active"]["id"] == second["id"] and page["hours_options"] == [1, 24, 72]
    old = next(g for g in page["grants"] if g["id"] == first["id"])
    assert not old["active"] and old["ended_by_name"] == "Olive Owner"  # a new grant replaces the one before
    tenant.post("/support-access", {"hours": 5}, 422)
    ended = tenant.post(f"/support-access/{second['id']}/end")
    assert not ended["active"] and ended["ended_at"]
    assert error(tenant.post(f"/support-access/{second['id']}/end", status=409)) == "grant_ended"
    assert tenant.get("/support-access")["active"] is None
    actions = [a["action"] for a in tenant.get("/audit-logs", params={"action": "support."})["items"]]
    assert actions.count("support.granted") == 2 and "support.ended" in actions


def test_only_owners_can_grant_support_access(tenant: Tenant):
    tenant.employee("Manager", "5555", first_name="Marc", email="marc@example.com", password="manager-pass-123")
    mc = new_client()
    tok = ok(mc.post(f"{API}/auth/login", json={"email": "marc@example.com", "password": "manager-pass-123"}))
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    r = ok(mc.get(f"{API}/support-access", headers=h), 403)
    assert error(r) == "permission_denied"
    ok(mc.post(f"{API}/support-access", json={"hours": 1}, headers=h), 403)


# ======================= support sessions =======================
def test_support_reads_the_account_and_every_write_is_refused(tenant: Tenant, helpdesk: Staff):
    m = tenant.simple_menu()
    grant(tenant)
    s = Support(helpdesk, tenant)
    me = s.get("/auth/me")
    assert me["scope"] == "support" and me["role_name"] == "Support (read-only)" and me["employee_id"] is None
    assert me["support"]["staff_name"] == "Hana Helpdesk" and "support.grant" not in me["permissions"]
    assert "menu.manage" in me["permissions"] and me["tenant_name"] == "Maple Group Inc."
    assert any(p["id"] == m["burger"]["id"] for p in s.get("/products"))
    assert s.get("/employees")
    # writes are refused before they reach the database...
    for method, path, body in (("POST", "/employees", {"first_name": "X", "role_id": tenant.roles["Server"]}),
                               ("PATCH", f"/products/{m['burger']['id']}", {"name": "Hacked"}),
                               ("PUT", f"/locations/{tenant.location_id}/staff-settings", {}),
                               ("DELETE", f"/products/{m['burger']['id']}", None),
                               ("POST", "/support-access", {"hours": 72})):
        assert error(s.send(method, path, body)) == "support_read_only"
    assert next(p for p in tenant.get("/products") if p["id"] == m["burger"]["id"])["name"] != "Hacked"
    # ...and the owner-only page stays closed to support
    assert error(s.get("/support-access", 403)) == "permission_denied"


def test_the_database_refuses_writes_in_a_support_transaction(tenant: Tenant):
    with SessionLocal() as db:
        set_tenant(db, uuid.UUID(tenant.me["tenant_id"]))
        db.execute(text("SELECT 1"))
        set_read_only(db)  # also applies to the transaction already open
        db.add(TenantNote(body="should not be written"))
        with pytest.raises(DBAPIError) as e:
            db.flush()
        assert e.value.orig.sqlstate == "25006"
        db.rollback()
        db.add(TenantNote(body="nor in the next transaction"))
        with pytest.raises(DBAPIError):
            db.flush()


def test_every_admin_page_can_be_read_in_a_support_view(tenant: Tenant, helpdesk: Staff):
    """Each GET of the restaurant's API that takes no path parameters answers (no server errors) for support."""
    tenant.simple_menu()
    grant(tenant)
    s = Support(helpdesk, tenant)
    skip = ("/platform", "/public", "/health", "/auth/refresh", "/devices/me", "/kitchen/device", "/pos/")
    failures = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if "GET" not in getattr(route, "methods", ()) or "{" in path or not path.startswith(API):
            continue
        rel = path[len(API):]
        if rel.startswith(skip):
            continue
        r = s.c.get(path, headers=s.h)
        if r.status_code >= 500 or r.status_code == 401:
            failures.append((rel, r.status_code, r.text[:200]))
    assert failures == []


def test_views_are_listed_for_the_owner_and_in_the_platform_audit_log(tenant: Tenant, helpdesk: Staff):
    owner = Staff("boss@tablyx.example")
    g = grant(tenant)
    s = Support(helpdesk, tenant)
    s.get("/products")
    s.get("/products")  # the same page again within five minutes is one entry
    s.get("/locations")
    views = tenant.get("/support-access")["views"]
    viewed = [v for v in views if v["action"] == "support.viewed"]
    assert sorted(v["path"] for v in viewed) == ["/locations", "/products"]
    assert all(v["staff"] == "Hana Helpdesk" and v["grant_id"] == g["id"] for v in viewed)
    assert any(v["action"] == "support.session_started" for v in views)
    # the admin app names the page it is on: the owner sees each page with the data read there
    page = {"X-Support-Page": "/admin/products"}
    for path in ("/products", "/menus", "/products"):
        ok(s.c.get(API + path, headers=s.h | page))
    grouped = tenant.get("/support-access")["views"][0]
    assert grouped["page"] == "/admin/products" and grouped["reads"] == ["/menus", "/products"]
    log = owner.get("/platform/audit", params={"tenant_id": tenant.me["tenant_id"]})
    rows = log["items"] if isinstance(log, dict) else log
    acts = [a["action"] for a in rows]
    assert acts.count("support.viewed") == 4 and "support.session_started" in acts and "support.granted" in acts
    grants = owner.get("/platform/support/grants")
    assert grants[0]["tenant_name"] == "Maple Group Inc." and grants[0]["views"] == 4 and grants[0]["active"]
    assert owner.get("/platform/support/grants", params={"active": True})[0]["id"] == g["id"]


def test_access_ends_when_the_owner_ends_it_or_the_grant_expires(tenant: Tenant, helpdesk: Staff):
    g = grant(tenant)
    s = Support(helpdesk, tenant)
    s.get("/products")
    tenant.post(f"/support-access/{g['id']}/end")
    assert error(s.get("/products", 401)) == "support_ended"
    g2 = grant(tenant, 1)
    s2 = Support(helpdesk, tenant)
    # the session never outlives the grant
    assert datetime.fromisoformat(s2.expires_at) <= datetime.fromisoformat(g2["until"]) + timedelta(seconds=1)
    sql("UPDATE support_grants SET until = now() - interval '1 second' WHERE id = :id", id=g2["id"])
    assert error(s2.get("/products", 401)) == "support_ended"
    assert error(helpdesk.post(f"/platform/support/{tenant.me['tenant_id']}/session", status=403)) == \
        "no_support_grant"
    # a new grant replaces the old one, whose sessions end with it
    grant(tenant)
    s3 = Support(helpdesk, tenant)
    grant(tenant, 1)
    assert error(s3.get("/products", 401)) == "support_ended"


def test_a_deactivated_platform_user_loses_the_support_session(tenant: Tenant, helpdesk: Staff):
    grant(tenant)
    s = Support(helpdesk, tenant)
    s.get("/products")
    sql("UPDATE platform_users SET session_epoch = session_epoch + 1 WHERE email = 'help@tablyx.example'")
    assert error(s.get("/products", 401)) == "support_ended"


def test_a_support_token_is_bound_to_one_tenant_and_one_grant(tenant: Tenant, client, helpdesk: Staff):
    other = Tenant(new_client())
    g = grant(tenant)
    grant(other)
    user = sql("SELECT id, session_epoch FROM platform_users WHERE email = 'help@tablyx.example'").one()
    forged, _ = create_jwt({"tid": other.me["tenant_id"], "gid": g["id"], "pid": user.id, "ep": user.session_epoch},
                           30, "support")
    r = ok(new_client().get(f"{API}/products", headers={"Authorization": f"Bearer {forged}"}), 401)
    assert error(r) == "support_ended"
    # an expired support token says the session ended
    expired, _ = create_jwt({"tid": tenant.me["tenant_id"], "gid": g["id"], "pid": user.id, "ep": user.session_epoch},
                            -1, "support")
    r = ok(new_client().get(f"{API}/products", headers={"Authorization": f"Bearer {expired}"}), 401)
    assert error(r) == "support_ended"
    # support tokens are not access tokens elsewhere: the platform API refuses them
    s = Support(helpdesk, tenant)
    ok(s.c.get(f"{API}/platform/overview", headers=s.h), 401)


def test_platform_roles_for_support_and_reports(tenant: Tenant):
    grant(tenant)
    billing_staff = Staff("bill@tablyx.example", role="billing", name="Bea Billing")
    r = billing_staff.post(f"/platform/support/{tenant.me['tenant_id']}/session", status=403)
    assert error(r) == "permission_denied"
    billing_staff.get("/platform/reports/summary")
    helpdesk = Staff("help2@tablyx.example", role="support")
    helpdesk.get("/platform/reports/summary", 403)
    helpdesk.get("/platform/support/grants")


# ======================= usage =======================
def test_nightly_usage_counts_per_tenant(tenant: Tenant):
    m = tenant.simple_menu()
    tenant.employee("Server", "1234", first_name="Sam")
    term = tenant.terminal()
    term.login("1234")
    for _ in range(2):
        term.post("/orders", {"channel": "takeout", "items": [burger(m)]}, 201)
    other = Tenant(new_client())
    today = datetime.now(UTC).date()
    with SessionLocal() as db:
        assert usage.snapshot(db, today) == 2
        assert usage.snapshot(db, today) == 2  # run again: the day's rows are replaced, not doubled
        db.commit()
    rows = {str(r.tenant_id): r for r in sql("SELECT * FROM tenant_usage_daily WHERE day = :d", d=today)}
    mine, theirs = rows[tenant.me["tenant_id"]], rows[other.me["tenant_id"]]
    assert (mine.locations, mine.devices, mine.staff, mine.orders_day, mine.orders_30d) == (1, 1, 2, 2, 2)
    assert mine.last_order_at is not None and mine.last_sign_in_at is not None
    assert (theirs.orders_day, theirs.staff) == (0, 1)
    staff = Staff("ops@tablyx.example")
    hist = staff.get(f"/platform/tenants/{tenant.me['tenant_id']}")["usage_history"]
    assert hist[-1]["day"] == today.isoformat() and hist[-1]["orders_30d"] == 2
    # the worker step fills in yesterday once, then waits for the next day (tenants that existed then)
    sql("UPDATE tenants SET created_at = created_at - interval '2 days'")
    assert usage.due(force=True) == 2
    assert usage.due(force=True) is None
    assert sql("SELECT count(*) FROM tenant_usage_daily WHERE day = :d", d=today - timedelta(days=1)).scalar() == 2


def test_tenants_near_a_limit_are_flagged(tenant: Tenant):
    staff = Staff("ops@tablyx.example")
    for i, pin in enumerate(("2001", "2002", "2003")):
        tenant.employee("Server", pin, first_name=f"S{i}")
    sql("UPDATE plans SET max_staff = 5 WHERE code = 'group'")  # 4 of 5 staff: 80%
    row = next(r for r in staff.get("/platform/tenants") if r["id"] == tenant.me["tenant_id"])
    assert "near_staff_limit" in row["flags"]
    assert staff.get("/platform/tenants", params={"attention": True})[0]["id"] == tenant.me["tenant_id"]
    tenant.employee("Server", "2004", first_name="S4")
    row = next(r for r in staff.get("/platform/tenants") if r["id"] == tenant.me["tenant_id"])
    assert "at_staff_limit" in row["flags"] and "near_staff_limit" not in row["flags"]


# ======================= reports =======================
def test_reports_and_csv_exports(tenant: Tenant):
    other = Tenant(new_client())
    owner = Staff("ops@tablyx.example")
    tid = tenant.me["tenant_id"]
    start = date.today().replace(day=1)
    owner.post(f"/platform/tenants/{tid}/invoices", {
        "period_start": start.isoformat(), "paid": {"method": "etransfer", "reference": "ref 1"}}, 201)
    rep = owner.get("/platform/reports/summary", params={"months": 3})
    assert rep["tenants"] == 2 and len(rep["signups"]) == 3
    assert rep["signups"][-1]["signups"] == 2 and rep["signups"][-1]["month"] == start.isoformat()
    by_status = {r["status"]: r["tenants"] for r in rep["by_status"]}
    assert by_status == {"active": 1, "trial": 1}
    group = next(p for p in rep["by_plan"] if p["plan_code"] == "group")
    assert (group["tenants"], group["paying"]) == (2, 1)
    t = rep["trials"]
    assert (t["started"], t["converted"], t["trialing"], t["lapsed"], t["rate"]) == (2, 1, 1, 0, 1.0)
    assert rep["mrr"][-1] == {"month": start.isoformat(), "mrr_cents": 29900, "paying_tenants": 1}
    assert rep["mrr_current_cents"] == 29900
    assert rep["largest"][0]["name"] == "Maple Group Inc."
    assert other.me["tenant_id"] in {r["tenant_id"] for r in rep["largest"]}
    for name in ("status", "plans", "signups", "trials", "mrr", "cancellations", "largest"):
        r = owner.c.get(f"{API}/platform/reports/{name}.csv", headers=owner.h, params={"months": 3})
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        assert f"tablyx-{name}-" in r.headers["content-disposition"]
        lines = r.content.decode("utf-8-sig").strip().splitlines()
        assert len(lines) >= 2
    mrr_csv = owner.c.get(f"{API}/platform/reports/mrr.csv", headers=owner.h, params={"months": 3}).text
    assert "299.00" in mrr_csv
    ok(owner.c.get(f"{API}/platform/reports/secrets.csv", headers=owner.h), 422)
    acts = [a["action"] for a in (lambda x: x["items"] if isinstance(x, dict) else x)(
        owner.get("/platform/audit", params={"action": "platform.report_exported"}))]
    assert len(acts) == 8
