"""agent proposals

Adds agent_proposals (actions an AI agent suggests, waiting for a person to approve or reject) and
agent_proposal_events (their audit trail). Only new tables, so existing data is untouched.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-17 13:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        'agent_proposals',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('proposal_no', sa.String(length=30), nullable=False),
        sa.Column('kind', sa.String(length=30), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('agent', sa.String(length=60), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False),
        sa.Column('requested_by_id', sa.Integer(), nullable=True),
        sa.Column('decided_by_id', sa.Integer(), nullable=True),
        sa.Column('decided_at', TS, nullable=True),
        sa.Column('decision_note', sa.Text(), nullable=False),
        sa.Column('result_type', sa.String(length=30), nullable=False),
        sa.Column('result_id', sa.Integer(), nullable=True),
        sa.Column('result_no', sa.String(length=40), nullable=False),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['requested_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['decided_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('proposal_no'),
    )
    op.create_index(op.f('ix_agent_proposals_kind'), 'agent_proposals', ['kind'], unique=False)
    op.create_index(op.f('ix_agent_proposals_status'), 'agent_proposals', ['status'], unique=False)

    op.create_table(
        'agent_proposal_events',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('proposal_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('action', sa.String(length=30), nullable=False),
        sa.Column('detail', sa.Text(), nullable=False),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['proposal_id'], ['agent_proposals.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_agent_proposal_events_proposal_id'), 'agent_proposal_events', ['proposal_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_agent_proposal_events_proposal_id'), table_name='agent_proposal_events')
    op.drop_table('agent_proposal_events')
    op.drop_index(op.f('ix_agent_proposals_status'), table_name='agent_proposals')
    op.drop_index(op.f('ix_agent_proposals_kind'), table_name='agent_proposals')
    op.drop_table('agent_proposals')
