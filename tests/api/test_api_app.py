"""U1.2: khung app – OpenAPI/docs dưới `/api/v1`, CORS theo cấu hình."""

import pytest

from co2.api.app import API_PREFIX, create_app
from co2.api.config import ApiSettings

pytestmark = pytest.mark.anyio


async def test_docs_page_and_openapi(offline_client):
    r = await offline_client.get("/api/v1/docs")
    assert r.status_code == 200
    assert "swagger" in r.text.lower()

    spec = (await offline_client.get("/api/v1/openapi.json")).json()
    assert "/api/v1/health" in spec["paths"]


async def test_nothing_outside_prefix(offline_client):
    # Mọi route nghiệp vụ nằm dưới /api/v1; không có /health, /docs ở gốc
    for path in ("/health", "/docs", "/openapi.json", "/docs/oauth2-redirect"):
        assert (await offline_client.get(path)).status_code == 404


def test_all_documented_paths_under_prefix():
    # Dùng OpenAPI thay vì `app.routes`: FastAPI mới gói router đã include thành đối tượng
    # `_IncludedRouter` không có `.path`, nên duyệt `app.routes` không đáng tin.
    paths = create_app(ApiSettings(auth_enabled=False)).openapi()["paths"]
    assert paths
    assert all(p.startswith(API_PREFIX + "/") for p in paths)


async def test_cors_off_by_default(offline_client):
    r = await offline_client.options(
        "/api/v1/health",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in r.headers


async def test_cors_allows_only_configured_origin(make_client):
    settings = ApiSettings(cors_origins=("http://localhost:5173",))
    async with make_client(settings) as c:
        ok = await c.options(
            "/api/v1/health",
            headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
        )
        bad = await c.options(
            "/api/v1/health",
            headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"},
        )
    assert ok.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in bad.headers
