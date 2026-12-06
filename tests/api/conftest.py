"""Fixture test API (U1.4c): client bất đồng bộ + app, không cần Docker trừ test `integration`.

Test async dùng plugin pytest của `anyio` (đã đi kèm FastAPI): đánh dấu `@pytest.mark.anyio`,
mọi fixture/test chạy trên asyncio (`anyio_backend` bên dưới).

`ASGITransport` của httpx **không** chạy `lifespan`, nên `make_client` tự chạy để
`app.state.engine`/`sessionmaker` có mặt như khi chạy thật.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from httpx import ASGITransport, AsyncClient

from co2.api.app import create_app
from co2.api.config import ApiSettings
from co2.api.db import make_async_engine
from co2.storage.config import PostgresSettings

# Cổng 1 không có dịch vụ nào lắng nghe: kết nối bị từ chối ngay (Postgres "tắt")
DEAD_POSTGRES = PostgresSettings(
    host="127.0.0.1", port=1, user="nobody", password="s3cret-pw", database="none"
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def make_client():
    """``async with make_client(settings=None, engine=None) as client`` – app + lifespan + client.

    Không truyền `engine` thì app tự tạo từ biến môi trường (Postgres thật, cho test integration);
    `client.app` là FastAPI để test gắn thêm route hoặc dependency override.
    """

    @asynccontextmanager
    async def _make(settings: ApiSettings | None = None, engine=None):
        app = create_app(settings or ApiSettings(), engine=engine)
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                client.app = app  # type: ignore[attr-defined]
                yield client

    return _make


@pytest.fixture
async def offline_client(make_client):
    """Client với Postgres không kết nối được (không cần Docker)."""
    engine = make_async_engine(DEAD_POSTGRES)
    try:
        async with make_client(engine=engine) as client:
            yield client
    finally:
        await engine.dispose()


@pytest.fixture
async def client(make_client):
    """Client dùng Postgres + S3 thật của stack Compose (chỉ dùng trong test `integration`)."""
    async with make_client() as c:
        yield c
