"""cash rounding to the nearest 5 cents on cash payments and cash refunds

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-19 10:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'c9d0e1f2a3b4'
down_revision: Union[str, Sequence[str], None] = 'b8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing rows were not rounded: they keep 0.
    for table in ('payments', 'refunds'):
        op.add_column(table, sa.Column('rounding_cents', sa.Integer(), server_default='0', nullable=False))
        op.create_check_constraint(f'ck_{table}_rounding_bounds', table, 'rounding_cents BETWEEN -2 AND 2')


def downgrade() -> None:
    for table in ('refunds', 'payments'):
        op.drop_constraint(f'ck_{table}_rounding_bounds', table, type_='check')
        op.drop_column(table, 'rounding_cents')
