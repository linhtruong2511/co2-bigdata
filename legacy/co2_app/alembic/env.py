import os
import sys
from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Ensure app root is on sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from db.models import Base
import geoalchemy2  # Ensure GeoAlchemy2 types and DDL hooks are registered

# add your model's MetaData object here
# for 'autogenerate' support
target_metadata = Base.metadata

def get_url() -> str:
    url = os.getenv("SYNC_DATABASE_URL") or os.getenv("DATABASE_URL") or config.get_main_option("sqlalchemy.url")
    if url:
        # Standardize sync driver to psycopg v3 if asyncpg or generic postgresql is passed
        if url.startswith("postgresql+asyncpg://"):
            url = url.replace("postgresql+asyncpg://", "postgresql+psycopg://")
        elif url.startswith("postgresql://") and not url.startswith("postgresql+"):
            url = url.replace("postgresql://", "postgresql+psycopg://")
    return url or "postgresql+psycopg://postgres:admin@db:5432/co2_db"

def include_object(object, name, type_, reflected, compare_to):
    # Ignore PostGIS internal spatial tables
    if type_ == "table" and name in ("spatial_ref_sys", "geometry_columns", "geography_columns"):
        return False
    return True

def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()

def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_url()

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
