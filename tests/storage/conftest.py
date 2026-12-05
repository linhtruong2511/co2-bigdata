"""Fixture dùng chung cho test cần CSDL Postgres tạm (không đụng CSDL `co2` thật)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

from co2.storage.config import Settings
from co2.storage.db import make_engine

ROOT = Path(__file__).resolve().parents[2]


def make_alembic_config(engine: Engine) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["engine"] = engine
    return cfg


@pytest.fixture
def alembic_config():
    """Hàm `engine -> Config` của Alembic trỏ vào CSDL đó."""
    return make_alembic_config


@pytest.fixture
def temp_engine():
    pg = Settings.from_env().postgres
    admin = make_engine(pg, isolation_level="AUTOCOMMIT")
    name = f"co2_migtest_{uuid.uuid4().hex[:10]}"
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    engine = make_engine(replace(pg, database=name))
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def migrated(temp_engine):
    """CSDL tạm đã `alembic upgrade head`."""
    command.upgrade(make_alembic_config(temp_engine), "head")
    return temp_engine
