"""tenant isolation: row-level security, runtime role grants, auth lookup function

Revision ID: a1b2c3d4e5f6
Revises: 8746c19dc370
"""
import os

from alembic import op

revision = "a1b2c3d4e5f6"
down_revision = "8746c19dc370"
branch_labels = None
depends_on = None

# Tables protected by the tenant policy (every table with a tenant_id column) + tenants itself.
TENANT_TABLES = [
    "audit_logs", "category_products", "devices", "dining_tables", "employee_locations", "employees",
    "floor_areas", "location_counters", "locations", "menu_categories", "menu_locations", "menus",
    "modifier_groups", "modifiers", "order_item_modifiers", "order_items", "order_taxes", "orders",
    "product_location_overrides", "product_modifier_groups", "product_variants", "products",
    "refresh_tokens", "restaurants", "roles", "tax_categories", "tax_rate_categories", "tax_rates",
]
CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def _app_role() -> str:
    role = os.environ.get("POS_DB_APP_ROLE", "pos_app")
    if not role.replace("_", "").isalnum():
        raise ValueError("invalid POS_DB_APP_ROLE")
    return role


def upgrade() -> None:
    app = _app_role()
    op.execute("CREATE OR REPLACE FUNCTION app_current_tenant() RETURNS uuid LANGUAGE sql STABLE AS "
               f"$$ SELECT {CURRENT_TENANT} $$")

    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON tenants USING (id = app_current_tenant()) "
               "WITH CHECK (id = app_current_tenant())")
    for t in TENANT_TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING (tenant_id = app_current_tenant()) "
                   "WITH CHECK (tenant_id = app_current_tenant())")

    # Sign-in starts before the tenant is known. This SECURITY DEFINER function (owned by the
    # schema owner, so not subject to RLS) resolves an email to (employee id, tenant id) only;
    # everything else is then read under the tenant policy.
    op.execute("""
        CREATE OR REPLACE FUNCTION auth_resolve_employee_email(p_email text)
        RETURNS TABLE (employee_id uuid, tenant_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
            SELECT e.id, e.tenant_id FROM employees e
            WHERE lower(e.email) = lower(p_email) AND e.email IS NOT NULL
            LIMIT 1
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION auth_resolve_employee_email(text) FROM PUBLIC")

    # Runtime role: data access only, no DDL; the audit log is append-only.
    op.execute(f"GRANT USAGE ON SCHEMA public TO {app}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {app}")
    op.execute(f"REVOKE ALL ON alembic_version FROM {app}")
    op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM {app}")
    op.execute(f"REVOKE DELETE ON tenants FROM {app}")
    op.execute(f"GRANT EXECUTE ON FUNCTION auth_resolve_employee_email(text) TO {app}")
    op.execute(f"GRANT EXECUTE ON FUNCTION app_current_tenant() TO {app}")


def downgrade() -> None:
    app = _app_role()
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {app}")
    op.execute("DROP FUNCTION IF EXISTS auth_resolve_employee_email(text)")
    for t in TENANT_TABLES + ["tenants"]:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
        op.execute(f"ALTER TABLE {t} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION IF EXISTS app_current_tenant()")
