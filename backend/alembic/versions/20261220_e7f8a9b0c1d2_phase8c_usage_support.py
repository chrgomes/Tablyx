"""phase8c usage and support access: nightly usage counts per tenant (platform data, counts only), and the
restaurant's time-limited grants that let Tablyx support view its data read-only (tenant-scoped, row-level security).
Owners get support.grant. platform_snapshot_usage(day) fills a day's counts for every tenant; platform_support_grants()
lists grants across tenants for the portal; platform_revenue_months(n) gives monthly recurring revenue from Tablyx's
own paid invoices.

Revision ID: e7f8a9b0c1d2
Revises: d6e7f8a9b0c1
Create Date: 2026-12-20 03:10:00.000000

"""
from typing import Sequence, Union

import os

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'e7f8a9b0c1d2'
down_revision: Union[str, Sequence[str], None] = 'd6e7f8a9b0c1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# One row per tenant for the given day (UTC): counts as they stand now, orders and closed sales on that day and in the
# 30 days ending that day, last order and last staff sign-in. Running it again for the same day replaces the row.
SNAPSHOT = """
    CREATE FUNCTION platform_snapshot_usage(d date)
    RETURNS integer LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public AS $$
    DECLARE
        n integer;
        day_start timestamptz := (d::timestamp AT TIME ZONE 'UTC');
        day_end timestamptz := ((d + 1)::timestamp AT TIME ZONE 'UTC');
        win_start timestamptz := ((d - 29)::timestamp AT TIME ZONE 'UTC');
    BEGIN
        INSERT INTO tenant_usage_daily AS u (day, tenant_id, locations, devices, staff, orders_day, sales_day_cents,
                                             orders_30d, sales_30d_cents, last_order_at, last_sign_in_at)
        SELECT d, t.id,
               (SELECT count(*) FROM locations l WHERE l.tenant_id = t.id AND l.is_active),
               (SELECT count(*) FROM devices v WHERE v.tenant_id = t.id AND v.status = 'active'),
               (SELECT count(*) FROM employees e WHERE e.tenant_id = t.id AND e.is_active),
               (SELECT count(*) FROM orders r WHERE r.tenant_id = t.id AND r.created_at >= day_start
                    AND r.created_at < day_end),
               (SELECT coalesce(sum(r.total_cents), 0) FROM orders r WHERE r.tenant_id = t.id
                    AND r.status = 'closed' AND r.closed_at >= day_start AND r.closed_at < day_end),
               (SELECT count(*) FROM orders r WHERE r.tenant_id = t.id AND r.created_at >= win_start
                    AND r.created_at < day_end),
               (SELECT coalesce(sum(r.total_cents), 0) FROM orders r WHERE r.tenant_id = t.id
                    AND r.status = 'closed' AND r.closed_at >= win_start AND r.closed_at < day_end),
               (SELECT max(r.created_at) FROM orders r WHERE r.tenant_id = t.id AND r.created_at < day_end),
               (SELECT max(e.last_login_at) FROM employees e WHERE e.tenant_id = t.id)
        FROM tenants t
        WHERE t.created_at < day_end
        ON CONFLICT (day, tenant_id) DO UPDATE SET
            locations = excluded.locations, devices = excluded.devices, staff = excluded.staff,
            orders_day = excluded.orders_day, sales_day_cents = excluded.sales_day_cents,
            orders_30d = excluded.orders_30d, sales_30d_cents = excluded.sales_30d_cents,
            last_order_at = excluded.last_order_at, last_sign_in_at = excluded.last_sign_in_at, created_at = now();
        GET DIAGNOSTICS n = ROW_COUNT;
        RETURN n;
    END $$"""

# Grants across tenants for the portal's Support access page, with how many pages support has viewed under each.
GRANTS = """
    CREATE FUNCTION platform_support_grants(max_rows integer)
    RETURNS TABLE (id uuid, tenant_id uuid, tenant_name text, granted_by_name text, hours integer, until timestamptz,
                   note text, created_at timestamptz, ended_at timestamptz, ended_by_name text, views bigint,
                   last_view_at timestamptz)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
        SELECT g.id, g.tenant_id, t.name::text, g.granted_by_name::text, g.hours, g.until, g.note::text, g.created_at,
               g.ended_at, g.ended_by_name::text, coalesce(v.n, 0), v.last_at
        FROM support_grants g JOIN tenants t ON t.id = g.tenant_id
        LEFT JOIN LATERAL (
            SELECT count(*) AS n, max(a.created_at) AS last_at FROM audit_logs a
            WHERE a.tenant_id = g.tenant_id AND a.action = 'support.viewed' AND a.entity_id = g.id) v ON true
        ORDER BY (g.ended_at IS NULL AND g.until > now()) DESC, g.created_at DESC
        LIMIT least(greatest(max_rows, 1), 500)
    $$"""

# Monthly recurring revenue: for each of the last n months, the paid invoice subtotals (before tax) whose period
# covers the month's last day (today for the current month), one invoice per tenant.
REVENUE = """
    CREATE FUNCTION platform_revenue_months(n integer)
    RETURNS TABLE (month date, mrr_cents bigint, paying_tenants bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
        WITH months AS (
            SELECT m::date AS month,
                   least((m + interval '1 month' - interval '1 day')::date, current_date) AS at_day
            FROM generate_series(date_trunc('month', current_date) - make_interval(months => least(greatest(n, 1), 60) - 1),
                                 date_trunc('month', current_date), interval '1 month') m),
        covering AS (
            SELECT DISTINCT ON (m.month, i.tenant_id) m.month, i.tenant_id, i.subtotal_cents
            FROM months m JOIN subscription_invoices i
              ON i.status = 'paid' AND i.period_start <= m.at_day AND i.period_end >= m.at_day
            ORDER BY m.month, i.tenant_id, i.period_start DESC)
        SELECT m.month, coalesce(sum(c.subtotal_cents), 0)::bigint, count(c.tenant_id)
        FROM months m LEFT JOIN covering c ON c.month = m.month
        GROUP BY m.month ORDER BY m.month
    $$"""

FUNCTIONS = ("platform_snapshot_usage(date)", "platform_support_grants(integer)", "platform_revenue_months(integer)")
NEW_ROLE_PERMISSIONS = {"Owner": ["support.grant"]}


def _app_role() -> str:
    role = os.environ.get("POS_DB_APP_ROLE", "pos_app")
    if not role.replace("_", "").isalnum():
        raise ValueError("invalid POS_DB_APP_ROLE")
    return role


def _perm_sql(add: bool) -> list[str]:
    out = []
    for role, perms in NEW_ROLE_PERMISSIONS.items():
        arr = "ARRAY[" + ", ".join(f"'{p}'" for p in perms) + "]::varchar[]"
        expr = (f"ARRAY(SELECT DISTINCT unnest(permissions || {arr}))" if add
                else f"ARRAY(SELECT unnest(permissions) EXCEPT SELECT unnest({arr}))")
        out.append(f"UPDATE roles SET permissions = {expr} WHERE is_system AND name = '{role}'")
    return out


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('tenant_usage_daily',
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.Column('locations', sa.Integer(), nullable=False),
    sa.Column('devices', sa.Integer(), nullable=False),
    sa.Column('staff', sa.Integer(), nullable=False),
    sa.Column('orders_day', sa.Integer(), nullable=False),
    sa.Column('sales_day_cents', sa.BigInteger(), nullable=False),
    sa.Column('orders_30d', sa.Integer(), nullable=False),
    sa.Column('sales_30d_cents', sa.BigInteger(), nullable=False),
    sa.Column('last_order_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_sign_in_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_tenant_usage_daily_tenant_id_tenants'),
                            ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('day', 'tenant_id', name=op.f('pk_tenant_usage_daily'))
    )
    op.create_index(op.f('ix_tenant_usage_daily_tenant_id'), 'tenant_usage_daily', ['tenant_id'], unique=False)
    op.create_table('support_grants',
    sa.Column('granted_by', sa.UUID(), nullable=True),
    sa.Column('granted_by_name', sa.String(length=200), nullable=True),
    sa.Column('hours', sa.Integer(), nullable=False),
    sa.Column('until', sa.DateTime(timezone=True), nullable=False),
    sa.Column('note', sa.String(length=500), nullable=True),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ended_by_name', sa.String(length=200), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['granted_by'], ['employees.id'], name=op.f('fk_support_grants_granted_by_employees'),
                            ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_support_grants_tenant_id_tenants'),
                            ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_support_grants'))
    )
    op.create_index(op.f('ix_support_grants_granted_by'), 'support_grants', ['granted_by'], unique=False)
    op.create_index(op.f('ix_support_grants_tenant_id'), 'support_grants', ['tenant_id'], unique=False)
    app = _app_role()
    op.execute("ALTER TABLE support_grants ENABLE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON support_grants USING (tenant_id = app_current_tenant()) "
               "WITH CHECK (tenant_id = app_current_tenant())")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON support_grants TO {app}")
    op.execute(f"GRANT SELECT ON tenant_usage_daily TO {app}")  # written only by platform_snapshot_usage()
    for sql in _perm_sql(True):
        op.execute(sql)
    for fn in (SNAPSHOT, GRANTS, REVENUE):
        op.execute(fn)
    for fn in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO {app}")


def downgrade() -> None:
    """Downgrade schema."""
    for fn in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {fn}")
    for sql in _perm_sql(False):
        op.execute(sql)
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON support_grants")
    op.drop_index(op.f('ix_support_grants_tenant_id'), table_name='support_grants')
    op.drop_index(op.f('ix_support_grants_granted_by'), table_name='support_grants')
    op.drop_table('support_grants')
    op.drop_index(op.f('ix_tenant_usage_daily_tenant_id'), table_name='tenant_usage_daily')
    op.drop_table('tenant_usage_daily')
