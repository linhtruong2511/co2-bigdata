"""Kết nối PostgreSQL bất đồng bộ cho API (SQLAlchemy `AsyncEngine` + asyncpg).

Pipeline và Alembic vẫn dùng psycopg đồng bộ (`co2.storage.db`); chỉ API dùng driver này.
Chọn asyncpg thay vì psycopg async: psycopg async không chạy trên `ProactorEventLoop` (mặc định
của asyncio trên Windows), còn asyncpg thì chạy (kết quả spike U1.4b ghi ở `docs/session.md`).
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from co2.storage.config import PostgresSettings, Settings


def make_async_engine(settings: PostgresSettings | None = None, **kwargs) -> AsyncEngine:
    """Tạo `AsyncEngine` mới (chưa kết nối). `kwargs` chuyển thẳng cho `create_async_engine`."""
    s = settings or Settings.from_env().postgres
    # URL.create tự mã hóa ký tự đặc biệt trong mật khẩu (không ghép chuỗi tay).
    url = URL.create(
        "postgresql+asyncpg",
        username=s.user,
        password=s.password,
        host=s.host,
        port=s.port,
        database=s.database,
    )
    kwargs.setdefault("pool_pre_ping", True)
    return create_async_engine(url, **kwargs)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: đối tượng vẫn đọc được sau commit (không lazy-load trong async)
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Dependency FastAPI: một phiên cho mỗi request, đóng khi xong."""
    async with request.app.state.sessionmaker() as session:
        yield session


async def check_postgres(engine: AsyncEngine) -> str:
    """Kiểm tra kết nối và có PostGIS; trả về chuỗi phiên bản PostGIS."""
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT PostGIS_Version()"))).scalar_one()
