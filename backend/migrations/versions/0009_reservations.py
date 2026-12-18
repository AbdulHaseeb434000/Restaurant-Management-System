"""reservations and waitlist

Adds table reservations (reservations) and the walk-in waitlist (waitlist_entries). Only adds
new tables, so existing data is untouched and the app works as before until they are used.

Also gives the new "reservations.manage" permission to the built-in front-of-house roles
(manager, cashier, waiter), which could use reservations before roles became editable.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-17 16:10:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)

# Frozen: permissions this migration adds to built-in roles (on top of 0007's GRANTS).
GRANTS = {'reservations.manage': ('manager', 'cashier', 'waiter')}


def upgrade() -> None:
    op.create_table(
        'reservations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('reservation_no', sa.String(length=30), nullable=False),
        sa.Column('customer_id', sa.Integer(), nullable=True),
        sa.Column('guest_name', sa.String(length=120), nullable=False),
        sa.Column('guest_phone', sa.String(length=40), nullable=False),
        sa.Column('party_size', sa.Integer(), nullable=False),
        sa.Column('reserved_at', TS, nullable=False),
        sa.Column('duration_minutes', sa.Integer(), nullable=False),
        sa.Column('table_id', sa.Integer(), nullable=True),
        sa.Column('special_requests', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('order_id', sa.Integer(), nullable=True),
        sa.Column('seated_at', TS, nullable=True),
        sa.Column('cancelled_at', TS, nullable=True),
        sa.Column('cancel_reason', sa.String(length=255), nullable=False),
        sa.Column('created_by_id', sa.Integer(), nullable=True),
        sa.Column('updated_at', TS, nullable=True),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id']),
        sa.ForeignKeyConstraint(['table_id'], ['dining_tables.id']),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id']),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_reservations_reservation_no'), 'reservations', ['reservation_no'], unique=True)
    op.create_index(op.f('ix_reservations_reserved_at'), 'reservations', ['reserved_at'], unique=False)
    op.create_index(op.f('ix_reservations_table_id'), 'reservations', ['table_id'], unique=False)
    op.create_index(op.f('ix_reservations_status'), 'reservations', ['status'], unique=False)

    op.create_table(
        'waitlist_entries',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('guest_name', sa.String(length=120), nullable=False),
        sa.Column('guest_phone', sa.String(length=40), nullable=False),
        sa.Column('party_size', sa.Integer(), nullable=False),
        sa.Column('quoted_wait_minutes', sa.Integer(), nullable=True),
        sa.Column('notes', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('table_id', sa.Integer(), nullable=True),
        sa.Column('order_id', sa.Integer(), nullable=True),
        sa.Column('seated_at', TS, nullable=True),
        sa.Column('removed_at', TS, nullable=True),
        sa.Column('created_by_id', sa.Integer(), nullable=True),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['table_id'], ['dining_tables.id']),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id']),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_waitlist_entries_status'), 'waitlist_entries', ['status'], unique=False)

    for perm, roles in GRANTS.items():
        for role in roles:
            op.execute(sa.text(
                "INSERT INTO role_permissions (role_key, permission) SELECT key, :perm FROM roles "
                "WHERE key = :role ON CONFLICT DO NOTHING"
            ).bindparams(perm=perm, role=role))


def downgrade() -> None:
    for perm in GRANTS:
        op.execute(sa.text("DELETE FROM role_permissions WHERE permission = :perm").bindparams(perm=perm))
    op.drop_index(op.f('ix_waitlist_entries_status'), table_name='waitlist_entries')
    op.drop_table('waitlist_entries')
    op.drop_index(op.f('ix_reservations_status'), table_name='reservations')
    op.drop_index(op.f('ix_reservations_table_id'), table_name='reservations')
    op.drop_index(op.f('ix_reservations_reserved_at'), table_name='reservations')
    op.drop_index(op.f('ix_reservations_reservation_no'), table_name='reservations')
    op.drop_table('reservations')
