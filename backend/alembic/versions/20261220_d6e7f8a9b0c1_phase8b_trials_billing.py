"""phase8b trials billing: one subscription row per tenant (billing state, trial and grace ends, Stripe ids), Tablyx's
own invoices to tenants, and the Stripe Billing webhook events applied once. Both tenant tables have row-level
security. Existing tenants start as active (nothing they use is blocked); beta testers start on a trial that their beta
covers. Owners get subscription.manage. The tenant overview gains billing columns; platform_invoices() lists invoices
across tenants; billing_resolve_tenant() maps a Stripe customer to its tenant for webhooks.

Revision ID: d6e7f8a9b0c1
Revises: c5d6e7f8a9b0
Create Date: 2026-12-20 00:40:38.841803

"""
from typing import Sequence, Union

import importlib.util
import os
from pathlib import Path

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd6e7f8a9b0c1'
down_revision: Union[str, Sequence[str], None] = 'c5d6e7f8a9b0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


OVERVIEW = """
    CREATE FUNCTION platform_tenant_overview()
    RETURNS TABLE (id uuid, name text, slug text, status text, plan_code text, created_at timestamptz,
                   suspended_at timestamptz, owner_email text, owner_name text, locations bigint, devices bigint,
                   staff bigint, orders_30d bigint, last_order_at timestamptz, extra_locations bigint,
                   extra_devices bigint, extra_staff bigint, beta_until date, billing_state text,
                   read_only_reason text, trial_ends_at timestamptz, grace_ends_at timestamptz, paid_through date,
                   stripe_subscription boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
        SELECT t.id, t.name::text, t.slug::text, t.status::text, t.plan_code::text, t.created_at, t.suspended_at,
               o.email::text, trim(o.first_name || ' ' || coalesce(o.last_name, ''))::text,
               (SELECT count(*) FROM locations l WHERE l.tenant_id = t.id AND l.is_active),
               (SELECT count(*) FROM devices d WHERE d.tenant_id = t.id AND d.status = 'active'),
               (SELECT count(*) FROM employees e WHERE e.tenant_id = t.id AND e.is_active),
               (SELECT count(*) FROM orders r WHERE r.tenant_id = t.id AND r.created_at >= now() - interval '30 days'),
               (SELECT max(r.created_at) FROM orders r WHERE r.tenant_id = t.id),
               coalesce(x.locations, 0), coalesce(x.devices, 0), coalesce(x.staff, 0), t.beta_until,
               s.state::text, s.read_only_reason::text, s.trial_ends_at, s.grace_ends_at, s.paid_through,
               s.stripe_subscription_id IS NOT NULL
        FROM tenants t
        LEFT JOIN tenant_subscriptions s ON s.tenant_id = t.id
        LEFT JOIN LATERAL (
            SELECT e.email, e.first_name, e.last_name FROM employees e JOIN roles ro ON ro.id = e.role_id
            WHERE e.tenant_id = t.id AND ro.is_system AND ro.name = 'Owner' AND e.email IS NOT NULL
            ORDER BY e.created_at LIMIT 1) o ON true
        LEFT JOIN LATERAL (
            SELECT sum(v.amount) FILTER (WHERE v.kind = 'locations') AS locations,
                   sum(v.amount) FILTER (WHERE v.kind = 'devices') AS devices,
                   sum(v.amount) FILTER (WHERE v.kind = 'staff') AS staff
            FROM tenant_overrides v
            WHERE v.tenant_id = t.id AND v.ended_at IS NULL AND (v.ends_on IS NULL OR v.ends_on >= current_date)) x
            ON true
    $$"""

# Invoices across tenants for the portal's Billing page (newest first). The only cross-tenant read of the table.
INVOICES = """
    CREATE FUNCTION platform_invoices(only_status text, max_rows integer)
    RETURNS TABLE (id uuid, tenant_id uuid, tenant_name text, number text, status text, period_start date,
                   period_end date, plan_code text, description text, subtotal_cents integer, tax_cents integer,
                   total_cents integer, currency text, due_on date, paid_at timestamptz, paid_via text,
                   payment_method text, reference text, hosted_url text, created_at timestamptz)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
        SELECT i.id, i.tenant_id, t.name::text, i.number::text, i.status::text, i.period_start, i.period_end,
               i.plan_code::text, i.description::text, i.subtotal_cents, i.tax_cents, i.total_cents, i.currency::text,
               i.due_on, i.paid_at, i.paid_via::text, i.payment_method::text, i.reference::text, i.hosted_url::text,
               i.created_at
        FROM subscription_invoices i JOIN tenants t ON t.id = i.tenant_id
        WHERE only_status IS NULL OR i.status = only_status
        ORDER BY i.created_at DESC
        LIMIT least(greatest(max_rows, 1), 500)
    $$"""

# Stripe webhooks name a customer, not a tenant: map it (ids only).
RESOLVE = """
    CREATE FUNCTION billing_resolve_tenant(customer text)
    RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
        SELECT tenant_id FROM tenant_subscriptions WHERE stripe_customer_id = customer
    $$"""

# Tenants the billing job looks after (trial ends, grace ends, reminders). Ids only.
TENANTS = """
    CREATE FUNCTION billing_tenants()
    RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
        SELECT s.tenant_id FROM tenant_subscriptions s JOIN tenants t ON t.id = s.tenant_id
        WHERE t.status NOT IN ('suspended', 'cancelled')
    $$"""

FUNCTIONS = ("platform_tenant_overview()", "platform_invoices(text, integer)", "billing_resolve_tenant(text)",
             "billing_tenants()")
NEW_ROLE_PERMISSIONS = {"Owner": ["subscription.manage"]}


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
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table('billing_events',
    sa.Column('id', sa.String(length=80), nullable=False),
    sa.Column('type', sa.String(length=80), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=True),
    sa.Column('livemode', sa.Boolean(), nullable=False),
    sa.Column('event_created_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_billing_events_tenant_id_tenants'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_billing_events'))
    )
    op.create_index(op.f('ix_billing_events_tenant_id'), 'billing_events', ['tenant_id'], unique=False)
    op.create_table('subscription_invoices',
    sa.Column('number', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('period_start', sa.Date(), nullable=False),
    sa.Column('period_end', sa.Date(), nullable=False),
    sa.Column('plan_code', sa.String(length=40), nullable=True),
    sa.Column('description', sa.String(length=300), nullable=False),
    sa.Column('subtotal_cents', sa.Integer(), nullable=False),
    sa.Column('tax_lines', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('tax_cents', sa.Integer(), nullable=False),
    sa.Column('total_cents', sa.Integer(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('province', sa.String(length=2), nullable=True),
    sa.Column('due_on', sa.Date(), nullable=True),
    sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('paid_via', sa.String(length=10), nullable=True),
    sa.Column('payment_method', sa.String(length=20), nullable=True),
    sa.Column('reference', sa.String(length=120), nullable=True),
    sa.Column('void_reason', sa.String(length=500), nullable=True),
    sa.Column('created_by_name', sa.String(length=120), nullable=True),
    sa.Column('stripe_invoice_id', sa.String(length=64), nullable=True),
    sa.Column('hosted_url', sa.String(length=500), nullable=True),
    sa.Column('pdf_url', sa.String(length=500), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_subscription_invoices_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_subscription_invoices')),
    sa.UniqueConstraint('number', name=op.f('uq_subscription_invoices_number')),
    sa.UniqueConstraint('stripe_invoice_id', name=op.f('uq_subscription_invoices_stripe_invoice_id'))
    )
    op.create_index(op.f('ix_subscription_invoices_tenant_id'), 'subscription_invoices', ['tenant_id'], unique=False)
    op.create_table('tenant_subscriptions',
    sa.Column('state', sa.String(length=20), nullable=False),
    sa.Column('read_only_reason', sa.String(length=30), nullable=True),
    sa.Column('state_changed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('trial_ends_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('grace_ends_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('paid_through', sa.Date(), nullable=True),
    sa.Column('billing_province', sa.String(length=2), nullable=True),
    sa.Column('stripe_customer_id', sa.String(length=64), nullable=True),
    sa.Column('stripe_subscription_id', sa.String(length=64), nullable=True),
    sa.Column('stripe_status', sa.String(length=30), nullable=True),
    sa.Column('current_period_end', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancel_at_period_end', sa.Boolean(), nullable=False),
    sa.Column('last_stripe_event_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('reminders_sent', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('tenant_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_tenant_subscriptions_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tenant_subscriptions')),
    sa.UniqueConstraint('stripe_customer_id', name=op.f('uq_tenant_subscriptions_stripe_customer_id')),
    sa.UniqueConstraint('stripe_subscription_id', name=op.f('uq_tenant_subscriptions_stripe_subscription_id')),
    sa.UniqueConstraint('tenant_id', name=op.f('uq_tenant_subscriptions_tenant_id'))
    )
    op.create_index(op.f('ix_tenant_subscriptions_tenant_id'), 'tenant_subscriptions', ['tenant_id'], unique=False)
    op.add_column('plans', sa.Column('stripe_product_id', sa.String(length=64), nullable=True))
    op.add_column('plans', sa.Column('stripe_price_id', sa.String(length=64), nullable=True))
    op.add_column('plans', sa.Column('stripe_extra_location_price_id', sa.String(length=64), nullable=True))
    # ### end Alembic commands ###
    app = _app_role()
    for t in ("tenant_subscriptions", "subscription_invoices"):
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING (tenant_id = app_current_tenant()) "
                   "WITH CHECK (tenant_id = app_current_tenant())")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON tenant_subscriptions, subscription_invoices, billing_events TO {app}")
    op.execute("CREATE SEQUENCE subscription_invoice_number_seq")
    op.execute(f"GRANT USAGE ON SEQUENCE subscription_invoice_number_seq TO {app}")
    # Existing tenants keep working (active, no end date). Beta testers get a trial that their beta covers.
    op.execute("""
        INSERT INTO tenant_subscriptions (tenant_id, state, state_changed_at, trial_ends_at, cancel_at_period_end,
                                          reminders_sent)
        SELECT id, CASE WHEN beta_until IS NOT NULL THEN 'trialing' ELSE 'active' END, now(),
               CASE WHEN beta_until IS NOT NULL THEN created_at + interval '14 days' END, false, '[]'::jsonb
        FROM tenants""")
    for sql in _perm_sql(True):
        op.execute(sql)
    op.execute("DROP FUNCTION platform_tenant_overview()")
    for fn in (OVERVIEW, INVOICES, RESOLVE, TENANTS):
        op.execute(fn)
    for fn in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO {app}")


def downgrade() -> None:
    """Downgrade schema."""
    for fn in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {fn}")
    prev = next(Path(__file__).parent.glob("*_c5d6e7f8a9b0_*.py"))
    spec = importlib.util.spec_from_file_location("_m8a1", prev)
    m8a1 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m8a1)
    op.execute(m8a1.OVERVIEW)
    op.execute("REVOKE ALL ON FUNCTION platform_tenant_overview() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION platform_tenant_overview() TO {_app_role()}")
    for sql in _perm_sql(False):
        op.execute(sql)
    op.execute("DROP SEQUENCE IF EXISTS subscription_invoice_number_seq")
    for t in ("tenant_subscriptions", "subscription_invoices"):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_column('plans', 'stripe_extra_location_price_id')
    op.drop_column('plans', 'stripe_price_id')
    op.drop_column('plans', 'stripe_product_id')
    op.drop_index(op.f('ix_tenant_subscriptions_tenant_id'), table_name='tenant_subscriptions')
    op.drop_table('tenant_subscriptions')
    op.drop_index(op.f('ix_subscription_invoices_tenant_id'), table_name='subscription_invoices')
    op.drop_table('subscription_invoices')
    op.drop_index(op.f('ix_billing_events_tenant_id'), table_name='billing_events')
    op.drop_table('billing_events')
    # ### end Alembic commands ###
