"""offline receipts: a receipt link for sales made offline.

The offline tablet makes a random receipt code for each sale and shows it to the customer as a QR code. The order
keeps only the code's SHA-256 (orders.receipt_hash). The public receipt page finds the order through
order_receipt_resolve(), a SECURITY DEFINER function that returns only the tenant id, like order_track_resolve().
An email asked for at the till is queued in the existing notifications outbox when the sale uploads.

Revision ID: c1d2e3f4a5b6
Revises: b0c1d2e3f4a5
Create Date: 2026-12-22 19:40:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c1d2e3f4a5b6'
down_revision: Union[str, Sequence[str], None] = 'b0c1d2e3f4a5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _app_role() -> str:
    role = os.environ.get("POS_DB_APP_ROLE", "pos_app")
    if not role.replace("_", "").isalnum():
        raise ValueError("invalid POS_DB_APP_ROLE")
    return role


def upgrade() -> None:
    op.add_column('orders', sa.Column('receipt_hash', sa.String(length=64), nullable=True))
    op.create_unique_constraint(op.f('uq_orders_receipt_hash'), 'orders', ['receipt_hash'])
    op.execute("""
        CREATE OR REPLACE FUNCTION order_receipt_resolve(p_hash text)
        RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
            SELECT o.tenant_id FROM orders o WHERE o.receipt_hash = p_hash LIMIT 1
        $$""")
    op.execute("REVOKE ALL ON FUNCTION order_receipt_resolve(text) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION order_receipt_resolve(text) TO {_app_role()}")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS order_receipt_resolve(text)")
    op.drop_constraint(op.f('uq_orders_receipt_hash'), 'orders', type_='unique')
    op.drop_column('orders', 'receipt_hash')
