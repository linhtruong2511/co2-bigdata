"""U1.3: `GET /api/v1/health` – trạng thái từng phần; lỗi một phần vẫn trả 200."""

import asyncio

import pytest

from co2 import __version__
from co2.api import health as health_mod
from co2.api.config import ApiSettings
from co2.api.db import get_session

pytestmark = pytest.mark.anyio


@pytest.fixture
def pg_ok(monkeypatch):
    async def fake(engine):
        return "3.5-test"

    monkeypatch.setattr(health_mod, "check_postgres", fake)


@pytest.fixture
def s3_ok(monkeypatch):
    monkeypatch.setattr(health_mod, "check_s3", list)


async def test_all_ok(offline_client, pg_ok, s3_ok):
    r = await offline_client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert body["checks"]["postgres"] == {"status": "ok", "detail": "PostGIS 3.5-test"}
    assert body["checks"]["s3"]["status"] == "ok"


async def test_postgres_down_is_partial_failure_not_500(offline_client, s3_ok):
    r = await offline_client.get("/api/v1/health")  # offline_client: Postgres cổng 1
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "degraded"
    assert body["checks"]["postgres"]["status"] == "error"
    assert body["checks"]["postgres"]["detail"]  # có tên loại lỗi
    assert body["checks"]["s3"]["status"] == "ok"  # phần còn lại vẫn báo bình thường
    # Phản hồi công khai: không lộ mật khẩu/host/người dùng kết nối
    assert "s3cret-pw" not in r.text
    assert "nobody" not in r.text


async def test_s3_missing_bucket_is_error(offline_client, pg_ok, monkeypatch):
    monkeypatch.setattr(health_mod, "check_s3", lambda: ["raw", "tmp"])
    body = (await offline_client.get("/api/v1/health")).json()
    assert body["status"] == "degraded"
    assert body["checks"]["s3"]["status"] == "error"
    assert body["checks"]["postgres"]["status"] == "ok"


async def test_s3_exception_does_not_leak_message(offline_client, pg_ok, monkeypatch):
    def boom():
        raise OSError("endpoint http://internal-host:8333 key AKIASECRET")

    monkeypatch.setattr(health_mod, "check_s3", boom)
    r = await offline_client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["checks"]["s3"] == {"status": "error", "detail": "OSError"}
    assert "AKIASECRET" not in r.text


async def test_slow_dependency_times_out(make_client, s3_ok, monkeypatch):
    async def slow(engine):
        await asyncio.sleep(5)

    monkeypatch.setattr(health_mod, "check_postgres", slow)
    async with make_client(ApiSettings(health_timeout_s=0.05)) as c:
        r = await c.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["checks"]["postgres"] == {"status": "error", "detail": "timeout"}


@pytest.mark.integration
async def test_health_against_real_stack(client):
    body = (await client.get("/api/v1/health")).json()
    assert body["status"] == "ok", body
    assert body["checks"]["postgres"]["detail"].startswith("PostGIS")


@pytest.mark.integration
async def test_get_session_dependency_runs_query(client):
    """U1.4b: `get_session` cấp phiên asyncpg chạy được truy vấn và đóng sau request."""
    from fastapi import Depends
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession

    @client.app.get("/api/v1/_probe")
    async def probe(session: AsyncSession = Depends(get_session)):
        return {"value": (await session.execute(text("SELECT 1"))).scalar_one()}

    r = await client.get("/api/v1/_probe")
    assert r.status_code == 200
    assert r.json() == {"value": 1}
