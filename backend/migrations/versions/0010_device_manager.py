"""device manager

Adds kitchen stations (kitchen_stations), the station of each menu category (station_categories),
devices (receipt printers, kitchen printers, KDS screens, card readers) and the stations each kitchen
device covers (device_stations). Only adds new tables, so existing data is untouched and the app works
as before until devices are set up: with no stations every item goes to every kitchen device.

Also gives the new "devices.manage" permission to the built-in manager role (admin has every permission).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-18 17:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0010'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)

# Frozen: permissions this migration adds to built-in roles.
GRANTS = {'devices.manage': ('manager',)}


def upgrade() -> None:
    op.create_table(
        'kitchen_stations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=60), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.create_table(
        'station_categories',
        sa.Column('category_id', sa.Integer(), nullable=False),
        sa.Column('station_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['category_id'], ['menu_categories.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['station_id'], ['kitchen_stations.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('category_id'),
    )
    op.create_index(op.f('ix_station_categories_station_id'), 'station_categories', ['station_id'], unique=False)
    op.create_table(
        'devices',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('connection', sa.String(length=20), nullable=False),
        sa.Column('host', sa.String(length=120), nullable=False),
        sa.Column('port', sa.Integer(), nullable=True),
        sa.Column('paper_width', sa.Integer(), nullable=False),
        sa.Column('copies', sa.Integer(), nullable=False),
        sa.Column('open_drawer', sa.Boolean(), nullable=False),
        sa.Column('provider', sa.String(length=60), nullable=False),
        sa.Column('terminal_id', sa.String(length=60), nullable=False),
        sa.Column('notes', sa.Text(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('pairing_code', sa.String(length=10), nullable=True),
        sa.Column('pairing_expires_at', TS, nullable=True),
        sa.Column('token_hash', sa.String(length=64), nullable=True),
        sa.Column('paired_at', TS, nullable=True),
        sa.Column('last_seen_at', TS, nullable=True),
        sa.Column('last_checked_at', TS, nullable=True),
        sa.Column('last_status', sa.String(length=20), nullable=False),
        sa.Column('last_error', sa.String(length=255), nullable=False),
        sa.Column('updated_at', TS, nullable=True),
        sa.Column('created_at', TS, server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('pairing_code'),
        sa.UniqueConstraint('token_hash'),
    )
    op.create_index(op.f('ix_devices_kind'), 'devices', ['kind'], unique=False)
    op.create_table(
        'device_stations',
        sa.Column('device_id', sa.Integer(), nullable=False),
        sa.Column('station_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['station_id'], ['kitchen_stations.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('device_id', 'station_id'),
    )

    for perm, roles in GRANTS.items():
        for role in roles:
            op.execute(sa.text(
                "INSERT INTO role_permissions (role_key, permission) SELECT key, :perm FROM roles "
                "WHERE key = :role ON CONFLICT DO NOTHING"
            ).bindparams(perm=perm, role=role))


def downgrade() -> None:
    for perm in GRANTS:
        op.execute(sa.text("DELETE FROM role_permissions WHERE permission = :perm").bindparams(perm=perm))
    op.drop_table('device_stations')
    op.drop_index(op.f('ix_devices_kind'), table_name='devices')
    op.drop_table('devices')
    op.drop_index(op.f('ix_station_categories_station_id'), table_name='station_categories')
    op.drop_table('station_categories')
    op.drop_table('kitchen_stations')
