"""quick service part 1: business types per location (restaurant, quick service, food truck, food cart) with the
counter settings they preset, a "here or to go" choice on counter orders (copied to kitchen tickets), and the Solo
plan for carts and stands.

Existing locations stay full-service restaurants with their current behaviour.

Revision ID: f8a9b0c1d2e3
Revises: e7f8a9b0c1d2
Create Date: 2026-12-22 15:00:00.000000

"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'f8a9b0c1d2e3'
down_revision: Union[str, Sequence[str], None] = 'e7f8a9b0c1d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOLO = dict(code="solo", name="Solo", description="Food carts and stands", price_cents=3900,
            extra_location_price_cents=0, included_locations=1, max_locations=1, max_devices=2,
            devices_per_location=None, max_staff=5, features=[], sort_order=5, is_active=True)


def upgrade() -> None:
    op.add_column('locations', sa.Column('business_type', sa.String(length=20), server_default='restaurant',
                                         nullable=False))
    op.add_column('locations', sa.Column('counter_mode', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('locations', sa.Column('fire_after_payment', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('locations', sa.Column('ask_customer_name', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('locations', sa.Column('show_floor', sa.Boolean(), server_default='true', nullable=False))
    op.create_check_constraint(
        op.f('ck_locations_business_type'), 'locations',
        "business_type IN ('restaurant', 'quick_service', 'food_truck', 'food_cart')")
    op.add_column('orders', sa.Column('dine_option', sa.String(length=10), nullable=True))
    op.create_check_constraint(op.f('ck_orders_dine_option'), 'orders', "dine_option IN ('here', 'to_go')")
    op.add_column('kitchen_tickets', sa.Column('dine_option', sa.String(length=10), nullable=True))
    op.execute(sa.text(
        "INSERT INTO plans (code, name, description, price_cents, extra_location_price_cents, included_locations, "
        "max_locations, max_devices, devices_per_location, max_staff, features, sort_order, is_active, "
        "created_at, updated_at) VALUES (:code, :name, :description, :price_cents, :extra_location_price_cents, "
        ":included_locations, :max_locations, :max_devices, :devices_per_location, :max_staff, "
        "CAST(:features AS jsonb), :sort_order, :is_active, now(), now()) ON CONFLICT (code) DO NOTHING"
    ).bindparams(**{**SOLO, "features": json.dumps(SOLO["features"])}))


def downgrade() -> None:
    # Tenants on Solo move to Starter, the nearest plan, before the plan goes.
    op.execute("UPDATE tenants SET plan_code = 'starter' WHERE plan_code = 'solo'")
    op.execute("DELETE FROM plans WHERE code = 'solo'")
    op.drop_column('kitchen_tickets', 'dine_option')
    op.drop_constraint(op.f('ck_orders_dine_option'), 'orders', type_='check')
    op.drop_column('orders', 'dine_option')
    op.drop_constraint(op.f('ck_locations_business_type'), 'locations', type_='check')
    for c in ('show_floor', 'ask_customer_name', 'fire_after_payment', 'counter_mode', 'business_type'):
        op.drop_column('locations', c)
