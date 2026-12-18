"""audit log and editable roles

Adds roles + role_permissions (editable roles, seeded so every built-in role keeps exactly the
access it had before) and audit_log (who did what, when). Only new tables; users.role keeps its
values, which are now keys of the roles table.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-17 16:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)

# Frozen copy of the defaults at the time of this migration (app/permissions.py may change later).
BUILT_IN = [
    ('admin', 'Admin', 'Owner or IT. Has every permission; cannot be changed.'),
    ('manager', 'Manager', 'Runs the restaurant day to day.'),
    ('cashier', 'Cashier', 'Takes orders and payments and runs a till.'),
    ('waiter', 'Waiter', 'Takes orders at tables.'),
    ('kitchen', 'Kitchen', 'Kitchen display and kitchen stock.'),
    ('storekeeper', 'Storekeeper', 'Stock, suppliers and purchasing.'),
]
_FOH = ('manager', 'cashier', 'waiter')
_TILL = ('manager', 'cashier')
_STORE = ('manager', 'storekeeper')
GRANTS = {
    'dashboard.view': _TILL, 'orders.take': _FOH, 'orders.discount': _TILL, 'orders.payment': _TILL,
    'orders.cancel': _TILL, 'orders.reopen': ('manager',), 'kitchen.view': ('manager', 'kitchen', 'cashier', 'waiter'),
    'tables.status': _FOH, 'customers.edit': _FOH, 'customers.delete': ('manager',), 'shifts.till': _TILL,
    'shifts.manage': ('manager',), 'expenses.manage': ('manager',), 'menu.manage': ('manager',),
    'menu.availability': ('manager', 'kitchen', 'cashier'), 'tables.manage': ('manager',),
    'settings.manage': ('manager',), 'inventory.view': (*_STORE, 'kitchen'), 'inventory.manage': _STORE,
    'inventory.adjust_kitchen': (*_STORE, 'kitchen'), 'inventory.adjust_store': _STORE,
    'purchase_orders.view': (*_STORE, 'kitchen'), 'purchase_orders.edit': _STORE,
    'purchase_orders.approve': ('manager',), 'staff.manage': ('manager',), 'reports.view': ('manager',),
    'reports.day_end': _TILL, 'analyst.use': ('manager',), 'ai.reorder': _STORE, 'ai.price_change': ('manager',),
    'audit.view': ('manager',),
}


def upgrade() -> None:
    roles = op.create_table(
        'roles',
        sa.Column('key', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=60), nullable=False),
        sa.Column('description', sa.String(length=255), nullable=False, server_default=''),
        sa.Column('is_system', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('key'),
    )
    perms = op.create_table(
        'role_permissions',
        sa.Column('role_key', sa.String(length=20), nullable=False),
        sa.Column('permission', sa.String(length=60), nullable=False),
        sa.ForeignKeyConstraint(['role_key'], ['roles.key'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('role_key', 'permission'),
    )
    op.create_table(
        'audit_log',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('user_name', sa.String(length=120), nullable=False, server_default=''),
        sa.Column('user_role', sa.String(length=20), nullable=False, server_default=''),
        sa.Column('action', sa.String(length=50), nullable=False),
        sa.Column('entity_type', sa.String(length=40), nullable=False, server_default=''),
        sa.Column('entity_id', sa.String(length=40), nullable=False, server_default=''),
        sa.Column('summary', sa.String(length=500), nullable=False, server_default=''),
        sa.Column('before', sa.Text(), nullable=False, server_default=''),
        sa.Column('after', sa.Text(), nullable=False, server_default=''),
        sa.Column('source', sa.String(length=20), nullable=False, server_default='user'),
        sa.Column('agent', sa.String(length=60), nullable=False, server_default=''),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_audit_log_created_at', 'audit_log', ['created_at'])
    op.create_index('ix_audit_log_user_id', 'audit_log', ['user_id'])
    op.create_index('ix_audit_log_action', 'audit_log', ['action'])
    op.create_index('ix_audit_log_entity_type', 'audit_log', ['entity_type'])

    op.bulk_insert(roles, [{'key': k, 'name': n, 'description': d, 'is_system': True} for k, n, d in BUILT_IN])
    op.bulk_insert(perms, [{'role_key': r, 'permission': p} for p, rs in sorted(GRANTS.items()) for r in rs])


def downgrade() -> None:
    op.drop_index('ix_audit_log_entity_type', table_name='audit_log')
    op.drop_index('ix_audit_log_action', table_name='audit_log')
    op.drop_index('ix_audit_log_user_id', table_name='audit_log')
    op.drop_index('ix_audit_log_created_at', table_name='audit_log')
    op.drop_table('audit_log')
    op.drop_table('role_permissions')
    op.drop_table('roles')
