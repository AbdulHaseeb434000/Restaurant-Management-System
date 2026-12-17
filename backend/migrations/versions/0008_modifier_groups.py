"""modifier groups

Adds menu modifiers: modifier_groups (Size, Add-ons, Spice level...), their modifier_options
(with an up-charge and an optional ingredient used per portion), the link table
menu_item_modifier_groups, and order_item_modifiers (the options chosen on each order line,
copied at sale time). order_items gets modifier_total, the per-portion up-charge already
included in unit_price. Only new tables and a defaulted column, so existing orders and menus
are untouched and items without modifier groups sell exactly as before.

Revision ID: 0008
Revises: 0006
Create Date: 2026-12-17 16:10:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)
MONEY = sa.Numeric(precision=12, scale=2)
QTY4 = sa.Numeric(precision=12, scale=4)


def upgrade() -> None:
    op.create_table(
        'modifier_groups',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('min_select', sa.Integer(), nullable=False),
        sa.Column('max_select', sa.Integer(), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.create_table(
        'modifier_options',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('group_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('price', MONEY, nullable=False),
        sa.Column('inventory_item_id', sa.Integer(), nullable=True),
        sa.Column('stock_qty', QTY4, nullable=False),
        sa.Column('is_default', sa.Boolean(), nullable=False),
        sa.Column('is_available', sa.Boolean(), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['group_id'], ['modifier_groups.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['inventory_item_id'], ['inventory_items.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_modifier_options_group_id'), 'modifier_options', ['group_id'], unique=False)
    op.create_table(
        'menu_item_modifier_groups',
        sa.Column('menu_item_id', sa.Integer(), nullable=False),
        sa.Column('group_id', sa.Integer(), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['menu_item_id'], ['menu_items.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['group_id'], ['modifier_groups.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('menu_item_id', 'group_id'),
    )
    op.create_table(
        'order_item_modifiers',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('order_item_id', sa.Integer(), nullable=False),
        sa.Column('option_id', sa.Integer(), nullable=True),
        sa.Column('group_name', sa.String(length=80), nullable=False),
        sa.Column('option_name', sa.String(length=80), nullable=False),
        sa.Column('price', MONEY, nullable=False),
        sa.Column('inventory_item_id', sa.Integer(), nullable=True),
        sa.Column('stock_qty', QTY4, nullable=False),
        sa.ForeignKeyConstraint(['order_item_id'], ['order_items.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['option_id'], ['modifier_options.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['inventory_item_id'], ['inventory_items.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_order_item_modifiers_order_item_id'), 'order_item_modifiers', ['order_item_id'], unique=False)
    op.create_index(op.f('ix_order_item_modifiers_option_id'), 'order_item_modifiers', ['option_id'], unique=False)
    op.add_column('order_items', sa.Column('modifier_total', MONEY, server_default='0', nullable=False))


def downgrade() -> None:
    op.drop_column('order_items', 'modifier_total')
    op.drop_index(op.f('ix_order_item_modifiers_option_id'), table_name='order_item_modifiers')
    op.drop_index(op.f('ix_order_item_modifiers_order_item_id'), table_name='order_item_modifiers')
    op.drop_table('order_item_modifiers')
    op.drop_table('menu_item_modifier_groups')
    op.drop_index(op.f('ix_modifier_options_group_id'), table_name='modifier_options')
    op.drop_table('modifier_options')
    op.drop_table('modifier_groups')
