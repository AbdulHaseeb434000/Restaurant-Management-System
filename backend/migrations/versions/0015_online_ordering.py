"""Customer ordering by web chat and WhatsApp

Adds online_orders (orders customers place by chat, waiting for staff to accept or reject them) and
online_chats (the short-lived conversations that build them), four settings columns
(online_ordering_enabled - off by default, online_ordering_takeaway, online_ordering_delivery,
opening_hours), and gives the new "online_orders.manage" permission to the built-in manager and cashier
roles (admin has every permission). Only additions, so existing data is untouched.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-19 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0015'
down_revision: Union[str, Sequence[str], None] = '0014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)
MONEY = sa.Numeric(12, 2)

# Frozen: permissions this migration adds to built-in roles.
GRANTS = {'online_orders.manage': ('manager', 'cashier')}


def upgrade() -> None:
    op.create_table(
        'online_orders',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ref', sa.String(length=20), nullable=False),
        sa.Column('channel', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('order_type', sa.String(length=20), nullable=False),
        sa.Column('customer_name', sa.String(length=120), nullable=False),
        sa.Column('customer_phone', sa.String(length=40), nullable=False),
        sa.Column('delivery_address', sa.Text(), nullable=False),
        sa.Column('notes', sa.Text(), nullable=False),
        sa.Column('lines', sa.Text(), nullable=False),
        sa.Column('subtotal', MONEY, nullable=False),
        sa.Column('tax_amount', MONEY, nullable=False),
        sa.Column('delivery_fee', MONEY, nullable=False),
        sa.Column('total', MONEY, nullable=False),
        sa.Column('reply_to', sa.String(length=40), nullable=False),
        sa.Column('order_id', sa.Integer(), nullable=True),
        sa.Column('decided_by_id', sa.Integer(), nullable=True),
        sa.Column('decided_at', TS, nullable=True),
        sa.Column('reject_reason', sa.String(length=255), nullable=False),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_online_orders_ref'), 'online_orders', ['ref'], unique=True)
    for col in ('channel', 'status', 'customer_phone', 'created_at'):
        op.create_index(op.f(f'ix_online_orders_{col}'), 'online_orders', [col], unique=False)

    op.create_table(
        'online_chats',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('channel', sa.String(length=20), nullable=False),
        sa.Column('key_hash', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('state', sa.Text(), nullable=False),
        sa.Column('history', sa.Text(), nullable=False),
        sa.Column('message_count', sa.Integer(), nullable=False),
        sa.Column('online_order_id', sa.Integer(), nullable=True),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.Column('last_message_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['online_order_id'], ['online_orders.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_online_chats_key_hash'), 'online_chats', ['key_hash'], unique=True)
    op.create_index(op.f('ix_online_chats_last_message_at'), 'online_chats', ['last_message_at'], unique=False)

    op.add_column('app_settings', sa.Column('online_ordering_enabled', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('app_settings', sa.Column('online_ordering_takeaway', sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column('app_settings', sa.Column('online_ordering_delivery', sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column('app_settings', sa.Column('opening_hours', sa.String(length=255), server_default='', nullable=False))

    for perm, roles in GRANTS.items():
        for role in roles:
            op.execute(sa.text(
                "INSERT INTO role_permissions (role_key, permission) SELECT key, :perm FROM roles "
                "WHERE key = :role ON CONFLICT DO NOTHING"
            ).bindparams(perm=perm, role=role))


def downgrade() -> None:
    for perm in GRANTS:
        op.execute(sa.text("DELETE FROM role_permissions WHERE permission = :perm").bindparams(perm=perm))
    for col in ('opening_hours', 'online_ordering_delivery', 'online_ordering_takeaway', 'online_ordering_enabled'):
        op.drop_column('app_settings', col)
    op.drop_index(op.f('ix_online_chats_last_message_at'), table_name='online_chats')
    op.drop_index(op.f('ix_online_chats_key_hash'), table_name='online_chats')
    op.drop_table('online_chats')
    for col in ('created_at', 'customer_phone', 'status', 'channel'):
        op.drop_index(op.f(f'ix_online_orders_{col}'), table_name='online_orders')
    op.drop_index(op.f('ix_online_orders_ref'), table_name='online_orders')
    op.drop_table('online_orders')
