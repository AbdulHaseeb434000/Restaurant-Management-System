"""AI insights (morning brief)

Adds ai_insight_runs (each run of the Insights Agent) and ai_insights (the cards it produced), two
settings columns (insights_enabled, insights_time: when the brief runs each morning), and gives the new
"ai.insights" permission to the built-in manager role (admin has every permission). Only additions, so
existing data is untouched.

Revision ID: 0012
Revises: 0010
Create Date: 2026-12-19 06:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0012'
down_revision: Union[str, Sequence[str], None] = '0010'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)

# Frozen: permissions this migration adds to built-in roles.
GRANTS = {'ai.insights': ('manager',)}


def upgrade() -> None:
    op.create_table(
        'ai_insight_runs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('brief_date', sa.Date(), nullable=False),
        sa.Column('trigger', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('requested_by_id', sa.Integer(), nullable=True),
        sa.Column('model', sa.String(length=80), nullable=False),
        sa.Column('headline', sa.String(length=300), nullable=False),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('dropped', sa.Integer(), nullable=False),
        sa.Column('started_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.Column('finished_at', TS, nullable=True),
        sa.ForeignKeyConstraint(['requested_by_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_ai_insight_runs_brief_date'), 'ai_insight_runs', ['brief_date'], unique=False)
    op.create_index(op.f('ix_ai_insight_runs_status'), 'ai_insight_runs', ['status'], unique=False)

    op.create_table(
        'ai_insights',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('run_id', sa.Integer(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('severity', sa.String(length=20), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('detail', sa.Text(), nullable=False),
        sa.Column('action', sa.String(length=40), nullable=False),
        sa.ForeignKeyConstraint(['run_id'], ['ai_insight_runs.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_ai_insights_run_id'), 'ai_insights', ['run_id'], unique=False)

    op.add_column('app_settings', sa.Column('insights_enabled', sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column('app_settings', sa.Column('insights_time', sa.String(length=5), server_default='07:00', nullable=False))

    for perm, roles in GRANTS.items():
        for role in roles:
            op.execute(sa.text(
                "INSERT INTO role_permissions (role_key, permission) SELECT key, :perm FROM roles "
                "WHERE key = :role ON CONFLICT DO NOTHING"
            ).bindparams(perm=perm, role=role))


def downgrade() -> None:
    for perm in GRANTS:
        op.execute(sa.text("DELETE FROM role_permissions WHERE permission = :perm").bindparams(perm=perm))
    op.drop_column('app_settings', 'insights_time')
    op.drop_column('app_settings', 'insights_enabled')
    op.drop_index(op.f('ix_ai_insights_run_id'), table_name='ai_insights')
    op.drop_table('ai_insights')
    op.drop_index(op.f('ix_ai_insight_runs_status'), table_name='ai_insight_runs')
    op.drop_index(op.f('ix_ai_insight_runs_brief_date'), table_name='ai_insight_runs')
    op.drop_table('ai_insight_runs')
