"""cash shifts

Adds till sessions (cash_shifts) with their cash movements, links payments to the shift they
were taken in, and adds the shift settings. Only adds tables and nullable / defaulted columns,
so existing data is untouched and the app works as before until shifts are used.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16 17:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MONEY = sa.Numeric(precision=12, scale=2)


def upgrade() -> None:
    op.create_table(
        'cash_shifts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('shift_no', sa.String(length=30), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('opening_float', MONEY, nullable=False),
        sa.Column('opening_notes', sa.Text(), nullable=False),
        sa.Column('opened_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('closed_by_id', sa.Integer(), nullable=True),
        sa.Column('counted_cash', MONEY, nullable=True),
        sa.Column('denominations', sa.Text(), nullable=False),
        sa.Column('closing_notes', sa.Text(), nullable=False),
        sa.Column('expected_cash', MONEY, nullable=True),
        sa.Column('variance', MONEY, nullable=True),
        sa.Column('over_tolerance', sa.Boolean(), nullable=False),
        sa.Column('cash_sales', MONEY, nullable=False),
        sa.Column('card_sales', MONEY, nullable=False),
        sa.Column('online_sales', MONEY, nullable=False),
        sa.Column('pay_ins', MONEY, nullable=False),
        sa.Column('pay_outs', MONEY, nullable=False),
        sa.Column('drops', MONEY, nullable=False),
        sa.Column('cash_refunds', MONEY, nullable=False),
        sa.Column('payment_count', sa.Integer(), nullable=False),
        sa.Column('order_count', sa.Integer(), nullable=False),
        sa.Column('discount_total', MONEY, nullable=False),
        sa.Column('void_count', sa.Integer(), nullable=False),
        sa.Column('void_value', MONEY, nullable=False),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reviewed_by_id', sa.Integer(), nullable=True),
        sa.Column('review_notes', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['closed_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['reviewed_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('shift_no'),
    )
    op.create_index(op.f('ix_cash_shifts_user_id'), 'cash_shifts', ['user_id'], unique=False)
    op.create_index(op.f('ix_cash_shifts_status'), 'cash_shifts', ['status'], unique=False)
    op.create_index(op.f('ix_cash_shifts_opened_at'), 'cash_shifts', ['opened_at'], unique=False)
    op.create_index(
        'uq_cash_shift_open_user', 'cash_shifts', ['user_id'], unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )

    op.create_table(
        'cash_movements',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('shift_id', sa.Integer(), nullable=False),
        sa.Column('movement_type', sa.String(length=20), nullable=False),
        sa.Column('amount', MONEY, nullable=False),
        sa.Column('reason', sa.String(length=255), nullable=False),
        sa.Column('order_id', sa.Integer(), nullable=True),
        sa.Column('ref_no', sa.String(length=40), nullable=False),
        sa.Column('expense_id', sa.Integer(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['shift_id'], ['cash_shifts.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['expense_id'], ['expenses.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_cash_movements_shift_id'), 'cash_movements', ['shift_id'], unique=False)

    op.add_column('payments', sa.Column('shift_id', sa.Integer(), nullable=True))
    op.create_index(op.f('ix_payments_shift_id'), 'payments', ['shift_id'], unique=False)
    op.create_foreign_key('fk_payments_shift_id', 'payments', 'cash_shifts', ['shift_id'], ['id'])

    op.add_column('app_settings', sa.Column('require_open_shift', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('app_settings', sa.Column('blind_close', sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column('app_settings', sa.Column('shift_variance_tolerance', MONEY, server_default='0', nullable=False))


def downgrade() -> None:
    op.drop_column('app_settings', 'shift_variance_tolerance')
    op.drop_column('app_settings', 'blind_close')
    op.drop_column('app_settings', 'require_open_shift')
    op.drop_constraint('fk_payments_shift_id', 'payments', type_='foreignkey')
    op.drop_index(op.f('ix_payments_shift_id'), table_name='payments')
    op.drop_column('payments', 'shift_id')
    op.drop_index(op.f('ix_cash_movements_shift_id'), table_name='cash_movements')
    op.drop_table('cash_movements')
    op.drop_index('uq_cash_shift_open_user', table_name='cash_shifts')
    op.drop_index(op.f('ix_cash_shifts_opened_at'), table_name='cash_shifts')
    op.drop_index(op.f('ix_cash_shifts_status'), table_name='cash_shifts')
    op.drop_index(op.f('ix_cash_shifts_user_id'), table_name='cash_shifts')
    op.drop_table('cash_shifts')
