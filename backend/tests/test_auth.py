from conftest import API, Tenant, new_client, ok


def test_register_seeds_tenant(tenant: Tenant):
    me = tenant.me
    assert me["role_name"] == "Owner" and me["scope"] == "admin" and me["all_locations"]
    assert "roles.manage" in me["permissions"]
    assert set(tenant.roles) == {"Owner", "Manager", "Server", "Cashier", "Kitchen"}
    assert set(tenant.tax_cats) == {"food", "alcohol", "exempt"}
    rates = tenant.get(f"/locations/{tenant.location_id}/tax-rates")
    assert [(r["name"], r["rate_percent"], r["needs_review"]) for r in rates] == [("HST", "13.0000", True)]


def test_register_rejects_duplicate_email_and_bad_province(client):
    t = Tenant(client)
    r = client.post(f"{API}/auth/register", json={
        "company_name": "X", "restaurant_name": "X", "owner_first_name": "A", "email": t.email.upper(),
        "password": "another-long-password", "location_name": "L", "province": "ON"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"
    r = client.post(f"{API}/auth/register", json={
        "company_name": "X", "restaurant_name": "X", "owner_first_name": "A", "email": "z@example.com",
        "password": "another-long-password", "location_name": "L", "province": "XX"})
    assert r.status_code == 422


def test_login_refresh_rotation_and_reuse_detection(tenant: Tenant):
    c = new_client()
    tok = ok(c.post(f"{API}/auth/login", json={"email": tenant.email, "password": tenant.password}))
    assert tok["scope"] == "admin"
    first_cookie = c.cookies.get("pos_refresh")
    assert first_cookie
    ok(c.post(f"{API}/auth/refresh"))
    assert c.cookies.get("pos_refresh") != first_cookie
    # Replaying the rotated (old) token revokes the whole session family.
    attacker = new_client()
    attacker.cookies.set("pos_refresh", first_cookie, path="/api/v1/auth")
    r = attacker.post(f"{API}/auth/refresh")
    assert r.status_code == 401 and r.json()["error"]["code"] == "refresh_reused"
    assert c.post(f"{API}/auth/refresh").status_code == 401


def test_logout_revokes_refresh(tenant: Tenant):
    c = new_client()
    ok(c.post(f"{API}/auth/login", json={"email": tenant.email, "password": tenant.password}))
    cookie = c.cookies.get("pos_refresh")
    assert c.post(f"{API}/auth/logout").status_code == 204
    c2 = new_client()
    c2.cookies.set("pos_refresh", cookie, path="/api/v1/auth")
    assert c2.post(f"{API}/auth/refresh").status_code == 401


def test_wrong_password_locks_account(tenant: Tenant):
    c = new_client()
    for _ in range(5):
        r = c.post(f"{API}/auth/login", json={"email": tenant.email, "password": "wrong-password!"})
        assert r.status_code == 401
    r = c.post(f"{API}/auth/login", json={"email": tenant.email, "password": tenant.password})
    assert r.status_code == 401 and r.json()["error"]["code"] == "account_locked"


def test_unknown_email_and_bad_token(client):
    r = client.post(f"{API}/auth/login", json={"email": "nobody@example.com", "password": "whatever-123"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_credentials"
    assert client.get(f"{API}/auth/me").status_code == 401
    assert client.get(f"{API}/auth/me", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_pin_login_requires_registered_device(tenant: Tenant):
    tenant.employee("Server", "1234")
    r = new_client().post(f"{API}/auth/pin-login", json={"pin": "1234"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "device_not_registered"
    term = tenant.terminal()
    me_tok = term.login("1234")
    assert me_tok["scope"] == "pos"
    me = term.get("/auth/me")
    assert me["scope"] == "pos" and me["location_id"] == tenant.location_id


def test_pin_lockout_per_device(tenant: Tenant):
    tenant.employee("Server", "1234")
    term = tenant.terminal()
    for _ in range(5):
        term.login("9999", status=401)
    r = term.client.post(f"{API}/auth/pin-login", json={"pin": "1234"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "pin_locked"


def test_pin_login_denied_at_unassigned_location(tenant: Tenant):
    other = tenant.post("/locations", {"restaurant_id": tenant.restaurant_id, "name": "Uptown", "province": "ON"}, 201)
    tenant.employee("Server", "4321")  # assigned to Downtown only
    term = tenant.terminal(location_id=other["id"])
    term.login("4321", status=401)
