from conftest import API, Tenant, new_client, ok


def manager_session(tenant: Tenant) -> Tenant:
    """An admin session for a Manager (no roles.manage, single location)."""
    tenant.post("/employees", {"first_name": "Mia", "role_id": tenant.roles["Manager"], "email": "mia@example.com",
                               "password": "manager-password-1", "location_ids": [tenant.location_id]}, 201)
    c = new_client()
    tok = ok(c.post(f"{API}/auth/login", json={"email": "mia@example.com", "password": "manager-password-1"}))
    m = object.__new__(Tenant)
    m.client, m.h = c, {"Authorization": f"Bearer {tok['access_token']}"}
    m.roles, m.location_id, m.restaurant_id = tenant.roles, tenant.location_id, tenant.restaurant_id
    return m


def test_employee_crud_and_pin_uniqueness(tenant: Tenant):
    e = tenant.employee("Server", "1111", first_name="Ana")
    assert e["has_pin"] and not e["has_password"] and e["location_ids"] == [tenant.location_id]
    r = tenant.client.post(f"{API}/employees", headers=tenant.h, json={
        "first_name": "Ben", "role_id": tenant.roles["Server"], "pin": "1111", "location_ids": [tenant.location_id]})
    assert r.status_code == 409 and "PIN" in r.json()["error"]["message"]
    upd = tenant.patch(f"/employees/{e['id']}", {"display_name": "Annie", "role_id": tenant.roles["Cashier"]})
    assert upd["display_name"] == "Annie" and upd["role_id"] == tenant.roles["Cashier"]
    tenant.put(f"/employees/{e['id']}/pin", {"pin": "2222"}, status=204)
    tenant.put(f"/employees/{e['id']}/pin", {"pin": "12"}, status=422)
    assert tenant.patch(f"/employees/{e['id']}", {"is_active": False})["is_active"] is False
    assert all(x["id"] != e["id"] for x in tenant.get("/employees"))


def test_location_required_for_location_scoped_roles(tenant: Tenant):
    r = tenant.client.post(f"{API}/employees", headers=tenant.h, json={
        "first_name": "X", "role_id": tenant.roles["Server"], "location_ids": []})
    assert r.status_code == 400 and r.json()["error"]["code"] == "location_required"


def test_manager_cannot_escalate(tenant: Tenant):
    m = manager_session(tenant)
    m.post("/employees", {"first_name": "Evil", "role_id": tenant.roles["Owner"], "location_ids": [tenant.location_id]},
           status=403)
    m.post("/roles", {"name": "Super", "permissions": ["roles.manage"]}, status=403)
    owner_id = tenant.me["employee_id"]
    m.patch(f"/employees/{owner_id}", {"is_active": False}, status=403)
    # but can manage servers
    m.post("/employees", {"first_name": "Sue", "role_id": tenant.roles["Server"], "pin": "3333",
                          "location_ids": [tenant.location_id]}, status=201)


def test_owner_cannot_lock_themselves_out(tenant: Tenant):
    me = tenant.me["employee_id"]
    r = tenant.client.patch(f"{API}/employees/{me}", headers=tenant.h, json={"is_active": False})
    assert r.status_code == 400 and r.json()["error"]["code"] == "self_change"
    tenant.patch(f"/roles/{tenant.roles['Owner']}", {"permissions": []}, status=400)
    tenant.delete(f"/roles/{tenant.roles['Server']}", status=400)


def test_custom_role(tenant: Tenant):
    r = tenant.post("/roles", {"name": "Host", "permissions": ["pos.access"]}, 201)
    assert r["permissions"] == ["pos.access"] and not r["is_system"]
    tenant.post("/roles", {"name": "Bad", "permissions": ["nope"]}, 422)
    tenant.patch(f"/roles/{r['id']}", {"permissions": ["pos.access", "orders.create"]})
    tenant.delete(f"/roles/{r['id']}")


def test_device_lifecycle(tenant: Tenant):
    term = tenant.terminal(name="Bar iPad")
    cur = term.get("/devices/current")
    assert cur["device"]["name"] == "Bar iPad" and cur["location_name"] == "Downtown"
    hb = term.post("/devices/current/heartbeat", {"category": "tablet", "os_name": "iPadOS", "app_version": "0.1.0"})
    assert hb["app_version"] == "0.1.0" and hb["nfc_available"] is False
    devices = tenant.get("/devices")
    assert [d["name"] for d in devices] == ["Bar iPad"]
    dev_id = devices[0]["id"]

    tenant.employee("Server", "1234")
    term.login("1234")
    # disabling a device ends its sessions immediately
    tenant.patch(f"/devices/{dev_id}", {"status": "disabled"})
    r = term.client.get(f"{API}/pos/tables", headers=term.h)
    assert r.status_code == 401 and r.json()["error"]["code"] == "device_revoked"
    tenant.patch(f"/devices/{dev_id}", {"status": "active"})
    assert term.client.get(f"{API}/pos/tables", headers=term.h).status_code == 200
    tenant.post(f"/devices/{dev_id}/revoke")
    term.login("1234", status=401)
    tenant.patch(f"/devices/{dev_id}", {"status": "active"}, status=400)


def test_pos_session_cannot_register_devices_or_manage(tenant: Tenant):
    tenant.employee("Server", "1234")
    term = tenant.terminal()
    term.login("1234")
    term.get("/employees", status=403)
    term.post("/products", {"restaurant_id": tenant.restaurant_id, "tax_category_id": tenant.tax_cats["food"],
                            "name": "x"}, status=403)


def test_audit_log_records_actions(tenant: Tenant):
    tenant.employee("Server", "1234")
    logs = tenant.get("/audit-logs")
    actions = [x["action"] for x in logs["items"]]
    assert "tenant.registered" in actions and "employee.created" in actions


def test_tax_rate_confirm_and_edit(tenant: Tenant):
    rate = tenant.get(f"/locations/{tenant.location_id}/tax-rates")[0]
    upd = tenant.patch(f"/tax-rates/{rate['id']}", {"needs_review": False,
                                                    "tax_category_ids": [tenant.tax_cats["food"]]})
    assert upd["needs_review"] is False and upd["tax_category_ids"] == [tenant.tax_cats["food"]]


def test_quebec_location_gets_gst_and_qst(tenant: Tenant):
    loc = tenant.post("/locations", {"restaurant_id": tenant.restaurant_id, "name": "Montréal", "province": "qc"}, 201)
    rates = tenant.get(f"/locations/{loc['id']}/tax-rates")
    assert [(r["name"], r["rate_percent"]) for r in rates] == [("GST", "5.0000"), ("QST", "9.9750")]
