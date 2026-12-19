"""Loss Prevention and Operations Monitor

Adds loss_scans (each run of the nightly Loss Prevention scan) and alerts (its findings, and the
Operations Monitor's late kitchen tickets and short-staffed hours), five settings columns
(loss_scan_enabled, loss_scan_time, variance_alert_pct, kitchen_delay_minutes, staffing_orders_per_person),
and gives the new "alerts.view" permission to the built-in manager role (admin has every permission).
Only additions, so existing data is untouched.

Revision ID: 0014
Revises: 0012
Create Date: 2026-12-19 08:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0014'
down_revision: Union[str, Sequence[str], None] = '0012'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)

# Frozen: permissions this migration adds to built-in roles.
GRANTS = {'alerts.view': ('manager',)}


def upgrade() -> None:
    op.create_table(
        'loss_scans',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('business_date', sa.Date(), nullable=False),
        sa.Column('trigger', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('requested_by_id', sa.Integer(), nullable=True),
        sa.Column('findings', sa.Integer(), nullable=False),
        sa.Column('new_alerts', sa.Integer(), nullable=False),
        sa.Column('explained', sa.Integer(), nullable=False),
        sa.Column('ai_status', sa.String(length=20), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('started_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.Column('finished_at', TS, nullable=True),
        sa.ForeignKeyConstraint(['requested_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_loss_scans_business_date'), 'loss_scans', ['business_date'], unique=False)
    op.create_index(op.f('ix_loss_scans_status'), 'loss_scans', ['status'], unique=False)

    op.create_table(
        'alerts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('dedupe_key', sa.String(length=200), nullable=False),
        sa.Column('kind', sa.String(length=30), nullable=False),
        sa.Column('category', sa.String(length=20), nullable=False),
        sa.Column('severity', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('business_date', sa.Date(), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('summary', sa.Text(), nullable=False),
        sa.Column('explanation', sa.Text(), nullable=False),
        sa.Column('explained_by', sa.String(length=60), nullable=False),
        sa.Column('facts', sa.Text(), nullable=False),
        sa.Column('staff_name', sa.String(length=120), nullable=False),
        sa.Column('station_name', sa.String(length=80), nullable=False),
        sa.Column('link', sa.String(length=40), nullable=False),
        sa.Column('scan_id', sa.Integer(), nullable=True),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.Column('acknowledged_at', TS, nullable=True),
        sa.Column('acknowledged_by_id', sa.Integer(), nullable=True),
        sa.Column('dismissed_at', TS, nullable=True),
        sa.Column('dismissed_by_id', sa.Integer(), nullable=True),
        sa.Column('dismiss_reason', sa.String(length=255), nullable=False),
        sa.Column('resolved_at', TS, nullable=True),
        sa.ForeignKeyConstraint(['scan_id'], ['loss_scans.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['acknowledged_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['dismissed_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('dedupe_key'),
    )
    for col in ('kind', 'category', 'status', 'business_date', 'created_at'):
        op.create_index(op.f(f'ix_alerts_{col}'), 'alerts', [col], unique=False)

    op.add_column('app_settings', sa.Column('loss_scan_enabled', sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column('app_settings', sa.Column('loss_scan_time', sa.String(length=5), server_default='05:00', nullable=False))
    op.add_column('app_settings', sa.Column('variance_alert_pct', sa.Numeric(6, 2), server_default='15', nullable=False))
    op.add_column('app_settings', sa.Column('kitchen_delay_minutes', sa.Integer(), server_default='20', nullable=False))
    op.add_column('app_settings', sa.Column('staffing_orders_per_person', sa.Numeric(6, 2), server_default='8', nullable=False))

    for perm, roles in GRANTS.items():
        for role in roles:
            op.execute(sa.text(
                "INSERT INTO role_permissions (role_key, permission) SELECT key, :perm FROM roles "
                "WHERE key = :role ON CONFLICT DO NOTHING"
            ).bindparams(perm=perm, role=role))


def downgrade() -> None:
    for perm in GRANTS:
        op.execute(sa.text("DELETE FROM role_permissions WHERE permission = :perm").bindparams(perm=perm))
    for col in ('staffing_orders_per_person', 'kitchen_delay_minutes', 'variance_alert_pct', 'loss_scan_time',
                'loss_scan_enabled'):
        op.drop_column('app_settings', col)
    for col in ('created_at', 'business_date', 'status', 'category', 'kind'):
        op.drop_index(op.f(f'ix_alerts_{col}'), table_name='alerts')
    op.drop_table('alerts')
    op.drop_index(op.f('ix_loss_scans_status'), table_name='loss_scans')
    op.drop_index(op.f('ix_loss_scans_business_date'), table_name='loss_scans')
    op.drop_table('loss_scans')
