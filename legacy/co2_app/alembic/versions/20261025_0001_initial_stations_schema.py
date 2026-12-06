"""initial stations schema

Revision ID: 20261025_0001
Revises: 
Create Date: 2026-10-25 00:01:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import geoalchemy2


# revision identifiers, used by Alembic.
revision: str = '20261025_0001'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Ensure PostGIS extension is available
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis;")

    # 1. Create co2_ground_stations table
    op.create_table(
        'co2_ground_stations',
        sa.Column('station_code', sa.String(length=50), nullable=False),
        sa.Column('station_id', sa.String(length=50), nullable=True),
        sa.Column('station_name', sa.String(length=255), nullable=False),
        sa.Column('address', sa.Text(), nullable=True),
        sa.Column('latitude', sa.Float(), nullable=False),
        sa.Column('longitude', sa.Float(), nullable=False),
        sa.Column('status', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('has_data', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            'geom',
            geoalchemy2.types.Geometry(
                geometry_type='POINT',
                srid=4326,
                from_text='ST_GeomFromEWKT',
                name='geometry'
            ),
            nullable=True
        ),
        sa.PrimaryKeyConstraint('station_code', name=op.f('pk_co2_ground_stations'))
    )
    op.create_index(
        op.f('ix_co2_ground_stations_station_code'),
        'co2_ground_stations',
        ['station_code'],
        unique=False
    )
    op.create_index(
        op.f('ix_co2_ground_stations_station_name'),
        'co2_ground_stations',
        ['station_name'],
        unique=False
    )
    op.create_index(
        op.f('ix_co2_ground_stations_has_data'),
        'co2_ground_stations',
        ['has_data'],
        unique=False
    )

    # 2. Create co2_station_measurements table
    op.create_table(
        'co2_station_measurements',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('station_code', sa.String(length=50), nullable=False),
        sa.Column('time', sa.DateTime(timezone=True), nullable=False),
        sa.Column('co', sa.Float(), nullable=True),
        sa.Column('no', sa.Float(), nullable=True),
        sa.Column('no2', sa.Float(), nullable=True),
        sa.Column('nox', sa.Float(), nullable=True),
        sa.Column('o3', sa.Float(), nullable=True),
        sa.Column('so2', sa.Float(), nullable=True),
        sa.Column('pm1', sa.Float(), nullable=True),
        sa.Column('pm2_5', sa.Float(), nullable=True),
        sa.Column('pm10', sa.Float(), nullable=True),
        sa.Column('tsp', sa.Float(), nullable=True),
        sa.Column('temperature', sa.Float(), nullable=True),
        sa.Column('humidity', sa.Float(), nullable=True),
        sa.Column('pressure', sa.Float(), nullable=True),
        sa.Column('wind_speed', sa.Float(), nullable=True),
        sa.Column('wind_direction', sa.Float(), nullable=True),
        sa.Column('radiation', sa.Float(), nullable=True),
        sa.Column('rainfall', sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(
            ['station_code'],
            ['co2_ground_stations.station_code'],
            name=op.f('fk_co2_station_measurements_station_code_co2_ground_stations'),
            ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_co2_station_measurements'))
    )
    op.create_index(
        op.f('ix_co2_station_measurements_station_code'),
        'co2_station_measurements',
        ['station_code'],
        unique=False
    )
    op.create_index(
        op.f('ix_co2_station_measurements_time'),
        'co2_station_measurements',
        ['time'],
        unique=False
    )
    op.create_index(
        'idx_station_time_lookup',
        'co2_station_measurements',
        ['station_code', 'time'],
        unique=False
    )


def downgrade() -> None:
    op.drop_index('idx_station_time_lookup', table_name='co2_station_measurements')
    op.drop_index(op.f('ix_co2_station_measurements_time'), table_name='co2_station_measurements')
    op.drop_index(op.f('ix_co2_station_measurements_station_code'), table_name='co2_station_measurements')
    op.drop_table('co2_station_measurements')

    op.drop_index(op.f('ix_co2_ground_stations_has_data'), table_name='co2_ground_stations')
    op.drop_index(op.f('ix_co2_ground_stations_station_name'), table_name='co2_ground_stations')
    op.drop_index(op.f('ix_co2_ground_stations_station_code'), table_name='co2_ground_stations')
    op.drop_table('co2_ground_stations')
