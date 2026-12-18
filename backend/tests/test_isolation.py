"""Tenant isolation is enforced by PostgreSQL row-level security, not only by application code."""
import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from conftest import Tenant, new_client


def test_tenants_cannot_see_each_other(tenant: Tenant):
    other = Tenant(new_client())
    menu = tenant.simple_menu()
    assert other.get("/products") == []
    other.get(f"/products/{menu['burger']['id']}", status=404)
    other.get(f"/locations/{tenant.location_id}", status=404)
    other.patch(f"/menus/{menu['menu']['id']}", {"name": "pwned"}, status=404)
    assert {r["name"] for r in other.get("/restaurants")} == {"Maple Bistro"}
    assert len(other.get("/restaurants")) == 1
    # Referencing another tenant's ids is rejected as missing.
    other.post("/menus", {"restaurant_id": tenant.restaurant_id, "name": "x"}, status=404)
    other.post("/products", {"restaurant_id": other.restaurant_id, "tax_category_id": tenant.tax_cats["food"],
                             "name": "x"}, status=404)


def test_cross_tenant_device_cannot_log_in_other_tenants_staff(tenant: Tenant):
    other = Tenant(new_client())
    other.employee("Server", "5555")
    term = tenant.terminal()
    term.login("5555", status=401)


@pytest.fixture
def app_engine():
    return create_engine(os.environ["POS_DATABASE_URL"])


def test_rls_hides_rows_without_tenant_context(tenant: Tenant, app_engine):
    tenant.simple_menu()
    with app_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM products")).scalar() == 0
        assert c.execute(text("SELECT count(*) FROM tenants")).scalar() == 0
        c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tenant.me["tenant_id"]})
        assert c.execute(text("SELECT count(*) FROM products")).scalar() == 3


def test_rls_blocks_writing_into_other_tenant(tenant: Tenant, app_engine):
    other = Tenant(new_client())
    with app_engine.connect() as c, pytest.raises(DBAPIError, match="row-level security"):
        c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": other.me["tenant_id"]})
        c.execute(text("INSERT INTO restaurants (id, tenant_id, name, is_active) "
                       "VALUES (gen_random_uuid(), :t, 'evil', true)"), {"t": tenant.me["tenant_id"]})


def test_audit_log_is_append_only(tenant: Tenant, app_engine):
    with app_engine.connect() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tenant.me["tenant_id"]})
        assert c.execute(text("SELECT count(*) FROM audit_logs")).scalar() >= 1
        with pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text("DELETE FROM audit_logs"))
