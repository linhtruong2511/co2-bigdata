import pytest
import httpx

BASE_URL = "http://localhost:8001"

@pytest.mark.asyncio
async def test_admin_co2_dashboard_served():
    """Kiểm tra giao diện telemetry admin được phục vụ tại /admin/co2."""
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        res = await client.get("/admin/co2")
        assert res.status_code == 200
        assert "CO2 Spatiotemporal Platform" in res.text
        assert "text/html" in res.headers.get("content-type", "")

@pytest.mark.asyncio
async def test_admin_co2_slash_dashboard_served():
    """Kiểm tra giao diện telemetry admin được phục vụ tại /admin/co2/."""
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        res = await client.get("/admin/co2/")
        assert res.status_code == 200
        assert "CO2 Spatiotemporal Platform" in res.text

@pytest.mark.asyncio
async def test_old_co2_route_removed_from_fastapi():
    """Đảm bảo FastAPI không còn giữ route /co2/ để nhường chỗ cho React Frontend."""
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        res = await client.get("/co2/")
        assert res.status_code == 404
