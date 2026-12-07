"""U2a.7: mọi route (trừ /health và /auth/login) cần token; cấu hình khóa; token xấu → 401.

Phần không cần Docker: các nhánh này bị chặn trước khi đụng Postgres (hoặc Postgres "tắt").
Luồng đăng nhập thật nằm ở `test_auth_flow.py` (integration).
"""

import re
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from tests.api.conftest import TEST_JWT_SECRET

from co2.api import security
from co2.api.app import API_PREFIX, create_app
from co2.api.config import ApiSettings
from co2.storage.config import ConfigError

pytestmark = pytest.mark.anyio

PUBLIC = {("get", f"{API_PREFIX}/health"), ("post", f"{API_PREFIX}/auth/login")}


def _operations(app) -> list[tuple[str, str]]:
    # `app.openapi()` thay vì duyệt `app.routes` (FastAPI mới gói router include thành
    # `_IncludedRouter` không có `.path`).
    return [
        (method, path)
        for path, item in app.openapi()["paths"].items()
        for method in item
        if method in {"get", "post", "put", "patch", "delete"}
    ]


def _fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def test_openapi_marks_every_route_but_the_public_ones_as_secured():
    app = create_app(ApiSettings(jwt_secret=TEST_JWT_SECRET))
    spec = app.openapi()
    ops = _operations(app)
    assert ops
    for method, path in ops:
        secured = bool(spec["paths"][path][method].get("security"))
        assert secured == ((method, path) not in PUBLIC), f"{method.upper()} {path}"


async def test_every_route_but_the_public_ones_answers_401_without_token(
    make_client, dead_engine
):
    async with make_client(engine=dead_engine, authenticated=False) as c:
        answers_401, other = set(), {}
        for method, path in _operations(c.app):
            r = await c.request(method, _fill(path))
            if r.status_code == 401:
                answers_401.add((method, path))
                assert r.headers["www-authenticate"] == "Bearer"
            else:
                other[(method, path)] = r.status_code
    # Đúng hai route công khai không trả 401; mọi route khác (kể cả router thêm sau này) có 401
    assert set(other) == PUBLIC, other
    assert len(answers_401) >= 10


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer"},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer not-a-jwt"},
        {"Authorization": "Bearer a.b.c"},
    ],
)
async def test_missing_or_garbage_token_is_401(make_client, dead_engine, headers):
    async with make_client(engine=dead_engine, authenticated=False) as c:
        r = await c.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 401


def _token(secret=TEST_JWT_SECRET, ttl=timedelta(minutes=5), user_id=1, alg="HS256"):
    now = datetime.now(UTC)
    claims = {"sub": str(user_id), "iat": now, "exp": now + ttl}
    return jwt.encode(claims, secret, algorithm=alg)


@pytest.mark.parametrize(
    "token",
    [
        _token(ttl=timedelta(minutes=-5)),  # hết hạn
        _token(secret="khac-" + "y" * 40),  # sai chữ ký
        jwt.encode({"sub": "1"}, TEST_JWT_SECRET, algorithm="HS256"),  # thiếu exp
    ],
    ids=["expired", "wrong-signature", "no-exp"],
)
async def test_bad_token_is_401_without_touching_the_database(make_client, dead_engine, token):
    # dead_engine: nếu code đụng DB trước khi kiểm token thì sẽ là 503, không phải 401
    async with make_client(engine=dead_engine, authenticated=False) as c:
        r = await c.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


async def test_valid_token_but_database_down_is_503_not_500(make_client, dead_engine):
    async with make_client(engine=dead_engine, authenticated=False) as c:
        r = await c.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {_token()}"})
    assert r.status_code == 503
    assert "CSDL" in r.json()["detail"] or "Cơ sở dữ liệu" in r.json()["detail"]


async def test_login_with_database_down_is_503(make_client, dead_engine):
    async with make_client(engine=dead_engine, authenticated=False) as c:
        r = await c.post("/api/v1/auth/login", json={"username": "a", "password": "b"})
    assert r.status_code == 503


@pytest.mark.parametrize("body", [{}, {"username": "a"}, {"password": "b"}, "x"])
async def test_login_rejects_malformed_body(make_client, dead_engine, body):
    async with make_client(engine=dead_engine, authenticated=False) as c:
        r = await c.post("/api/v1/auth/login", json=body)
    assert r.status_code == 422


# ---------------------------------------------------------------- cấu hình khóa JWT
def test_app_refuses_to_start_without_jwt_secret():
    with pytest.raises(ConfigError, match="API_JWT_SECRET"):
        create_app(ApiSettings())


def test_app_refuses_a_short_jwt_secret():
    with pytest.raises(ConfigError, match="API_JWT_SECRET"):
        create_app(ApiSettings(jwt_secret="ngan"))


def test_secret_is_not_in_settings_repr():
    assert TEST_JWT_SECRET not in repr(ApiSettings(jwt_secret=TEST_JWT_SECRET))


def test_secret_not_needed_when_auth_disabled():
    create_app(ApiSettings(auth_enabled=False))


async def test_auth_disabled_treats_everyone_as_dev_user(make_client, dead_engine):
    settings = ApiSettings(auth_enabled=False)
    async with make_client(settings, engine=dead_engine, authenticated=False) as c:
        r = await c.get("/api/v1/auth/me")
    assert r.status_code == 200
    assert r.json() == {"id": 0, "username": "dev"}


def test_token_ttl_follows_settings():
    token, expires_in = security.create_access_token(1, TEST_JWT_SECRET, timedelta(minutes=7))
    assert expires_in == 420
    assert security.decode_access_token(token, TEST_JWT_SECRET) == 1
