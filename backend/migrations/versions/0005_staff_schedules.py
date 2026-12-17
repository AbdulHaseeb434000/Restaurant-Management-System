"""staff schedules and time clock

Adds the staff roster (roster_shifts), clock in / out records (time_entries with their
time_breaks), an optional hourly rate per user for labour cost estimates, and the time clock
settings. Only adds tables and defaulted columns, so existing data is untouched and the app
works as before until rosters or the time clock are used.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-16 18:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MONEY = sa.Numeric(precision=12, scale=2)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        'roster_shifts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('shift_date', sa.Date(), nullable=False),
        sa.Column('start_at', TS, nullable=False),
        sa.Column('end_at', TS, nullable=False),
        sa.Column('break_minutes', sa.Integer(), nullable=False),
        sa.Column('position', sa.String(length=40), nullable=False),
        sa.Column('notes', sa.String(length=255), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('published_at', TS, nullable=True),
        sa.Column('created_by_id', sa.Integer(), nullable=True),
        sa.Column('updated_at', TS, nullable=True),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_roster_shifts_user_id'), 'roster_shifts', ['user_id'], unique=False)
    op.create_index(op.f('ix_roster_shifts_shift_date'), 'roster_shifts', ['shift_date'], unique=False)
    op.create_index(op.f('ix_roster_shifts_start_at'), 'roster_shifts', ['start_at'], unique=False)
    op.create_index(op.f('ix_roster_shifts_status'), 'roster_shifts', ['status'], unique=False)

    op.create_table(
        'time_entries',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('roster_shift_id', sa.Integer(), nullable=True),
        sa.Column('work_date', sa.Date(), nullable=False),
        sa.Column('clock_in_at', TS, nullable=False),
        sa.Column('clock_out_at', TS, nullable=True),
        sa.Column('break_minutes', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('notes', sa.String(length=255), nullable=False),
        sa.Column('clock_in_by_id', sa.Integer(), nullable=True),
        sa.Column('clock_out_by_id', sa.Integer(), nullable=True),
        sa.Column('edited_at', TS, nullable=True),
        sa.Column('edited_by_id', sa.Integer(), nullable=True),
        sa.Column('edit_reason', sa.String(length=255), nullable=False),
        sa.Column('approved_at', TS, nullable=True),
        sa.Column('approved_by_id', sa.Integer(), nullable=True),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['roster_shift_id'], ['roster_shifts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['clock_in_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['clock_out_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['edited_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['approved_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_time_entries_user_id'), 'time_entries', ['user_id'], unique=False)
    op.create_index(op.f('ix_time_entries_roster_shift_id'), 'time_entries', ['roster_shift_id'], unique=False)
    op.create_index(op.f('ix_time_entries_work_date'), 'time_entries', ['work_date'], unique=False)
    op.create_index(op.f('ix_time_entries_clock_in_at'), 'time_entries', ['clock_in_at'], unique=False)
    op.create_index(op.f('ix_time_entries_status'), 'time_entries', ['status'], unique=False)
    op.create_index(
        'uq_time_entry_open_user', 'time_entries', ['user_id'], unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )

    op.create_table(
        'time_breaks',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('entry_id', sa.Integer(), nullable=False),
        sa.Column('start_at', TS, nullable=False),
        sa.Column('end_at', TS, nullable=True),
        sa.ForeignKeyConstraint(['entry_id'], ['time_entries.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_time_breaks_entry_id'), 'time_breaks', ['entry_id'], unique=False)

    op.add_column('users', sa.Column('hourly_rate', MONEY, server_default='0', nullable=False))

    op.add_column('app_settings', sa.Column('clock_in_early_minutes', sa.Integer(), server_default='30', nullable=False))
    op.add_column('app_settings', sa.Column('late_grace_minutes', sa.Integer(), server_default='5', nullable=False))
    op.add_column('app_settings', sa.Column('require_schedule_for_clock_in', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('app_settings', sa.Column('require_clock_in_for_till', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('app_settings', sa.Column('weekly_overtime_hours', sa.Numeric(precision=5, scale=2), server_default='48', nullable=False))


def downgrade() -> None:
    op.drop_column('app_settings', 'weekly_overtime_hours')
    op.drop_column('app_settings', 'require_clock_in_for_till')
    op.drop_column('app_settings', 'require_schedule_for_clock_in')
    op.drop_column('app_settings', 'late_grace_minutes')
    op.drop_column('app_settings', 'clock_in_early_minutes')
    op.drop_column('users', 'hourly_rate')
    op.drop_index(op.f('ix_time_breaks_entry_id'), table_name='time_breaks')
    op.drop_table('time_breaks')
    op.drop_index('uq_time_entry_open_user', table_name='time_entries')
    for col in ('status', 'clock_in_at', 'work_date', 'roster_shift_id', 'user_id'):
        op.drop_index(op.f(f'ix_time_entries_{col}'), table_name='time_entries')
    op.drop_table('time_entries')
    for col in ('status', 'start_at', 'shift_date', 'user_id'):
        op.drop_index(op.f(f'ix_roster_shifts_{col}'), table_name='roster_shifts')
    op.drop_table('roster_shifts')
