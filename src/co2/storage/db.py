"""Kết nối PostgreSQL (CSDL `co2`) qua SQLAlchemy + psycopg 3."""

from __future__ import annotations

from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL

from co2.storage.config import PostgresSettings, Settings


def make_engine(settings: PostgresSettings | None = None, **kwargs) -> Engine:
    """Tạo Engine mới. `kwargs` chuyển thẳng cho `create_engine`."""
    s = settings or Settings.from_env().postgres
    # URL.create tự mã hóa ký tự đặc biệt trong mật khẩu (không ghép chuỗi tay).
    url = URL.create(
        "postgresql+psycopg",
        username=s.user,
        password=s.password,
        host=s.host,
        port=s.port,
        database=s.database,
    )
    kwargs.setdefault("pool_pre_ping", True)
    return create_engine(url, **kwargs)


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Engine dùng chung của tiến trình (cấu hình lấy từ môi trường)."""
    return make_engine()


def check_postgres(engine: Engine | None = None) -> str:
    """Kiểm tra kết nối và có PostGIS; trả về chuỗi phiên bản PostGIS."""
    with (engine or get_engine()).connect() as conn:
        return conn.execute(text("SELECT PostGIS_Version()")).scalar_one()
