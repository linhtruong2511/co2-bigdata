"""Fixture test API (U1.4c): client bất đồng bộ + app, không cần Docker trừ test `integration`.

Test async dùng plugin pytest của `anyio` (đã đi kèm FastAPI): đánh dấu `@pytest.mark.anyio`,
mọi fixture/test chạy trên asyncio (`anyio_backend` bên dưới).

`ASGITransport` của httpx **không** chạy `lifespan`, nên `make_client` tự chạy để
`app.state.engine`/`sessionmaker` có mặt như khi chạy thật.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from co2.api import auth, security, users
from co2.api.app import create_app
from co2.api.config import ApiSettings
from co2.api.db import make_async_engine
from co2.api.lake import Lake
from co2.storage import paths
from co2.storage.config import PostgresSettings, Settings
from co2.storage.models import User

# Khóa ký JWT của test (đủ dài để qua `ApiSettings.validate`)
TEST_JWT_SECRET = "test-secret-" + "x" * 40

# Cổng 1 không có dịch vụ nào lắng nghe: kết nối bị từ chối ngay (Postgres "tắt")
DEAD_POSTGRES = PostgresSettings(
    host="127.0.0.1", port=1, user="nobody", password="s3cret-pw", database="none"
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def make_client():
    """``async with make_client(settings=None, engine=None, lake=None, airflow=None) as client`` – app
    + lifespan + client.

    Không truyền `engine` thì app tự tạo từ biến môi trường (Postgres thật, cho test integration);
    `lake` là kho sounding (xem fixture `soundings`); `airflow` là `AirflowClient` (test dùng
    `MockTransport`);
    `client.app` là FastAPI để test gắn thêm route hoặc dependency override.

    `settings` không có khóa JWT thì được điền `TEST_JWT_SECRET`. Mặc định (`authenticated=True`)
    dependency `current_user` bị thay bằng một người dùng giả, để test endpoint dữ liệu không phải
    lo đăng nhập; test về đăng nhập truyền `authenticated=False`.
    """

    @asynccontextmanager
    async def _make(
        settings: ApiSettings | None = None,
        engine=None,
        lake=None,
        airflow=None,
        *,
        authenticated: bool = True,
    ):
        settings = settings or ApiSettings()
        if not settings.jwt_secret:
            settings = replace(settings, jwt_secret=TEST_JWT_SECRET)
        app = create_app(settings, engine=engine, lake=lake, airflow=airflow)
        if authenticated:
            app.dependency_overrides[auth.current_user] = lambda: auth.CurrentUser(1, "tester")
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                client.app = app  # type: ignore[attr-defined]
                yield client

    return _make


@pytest.fixture
async def dead_engine():
    """Engine trỏ vào Postgres "tắt" (chưa kết nối, nên không cần Docker)."""
    engine = make_async_engine(DEAD_POSTGRES)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def offline_client(make_client, dead_engine):
    """Client với Postgres không kết nối được (không cần Docker)."""
    async with make_client(engine=dead_engine) as client:
        yield client


@pytest.fixture
async def client(make_client):
    """Client dùng Postgres + S3 thật của stack Compose (chỉ dùng trong test `integration`)."""
    async with make_client() as c:
        yield c


# ---------------------------------------------------------------- đăng nhập (U2a)
@pytest.fixture
async def auth_engine():
    """Engine tới Postgres thật nhưng trong **schema tạm** chỉ có bảng `users` (không đụng bảng
    thật, không cần PostGIS/migration); xóa schema khi xong. Chỉ test `integration` dùng."""
    pg = Settings.from_env().postgres
    schema = f"co2_authtest_{uuid.uuid4().hex[:10]}"
    admin = make_async_engine(pg)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = make_async_engine(pg, connect_args={"server_settings": {"search_path": schema}})
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: User.__table__.create(c))
        yield engine
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.dispose()


@pytest.fixture
async def auth_client(make_client, auth_engine):
    """Client thật (không giả người dùng) trên schema tạm."""
    async with make_client(engine=auth_engine, authenticated=False) as c:
        yield c


@pytest.fixture
def add_user(auth_client):
    """``await add_user("alice", "mat-khau-dai-du") -> User`` (băm thật, ghi vào schema tạm)."""

    async def _add(username: str, password: str = "mat-khau-hop-le-1") -> User:
        async with auth_client.app.state.sessionmaker() as session:
            return await users.create(session, username, security.hash_password(password))

    return _add


@pytest.fixture
def add_user_for():
    """Như `add_user` nhưng cho client tự dựng (đổi cấu hình): ``await add_user_for(client, "a")``."""

    async def _add(client, username: str, password: str = "mat-khau-hop-le-1") -> User:
        async with client.app.state.sessionmaker() as session:
            return await users.create(session, username, security.hash_password(password))

    return _add


async def login(client, username: str, password: str = "mat-khau-hop-le-1"):
    return await client.post("/api/v1/auth/login", json={"username": username, "password": password})


async def bearer(client, username: str, password: str = "mat-khau-hop-le-1") -> dict[str, str]:
    r = await login(client, username, password)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


# ---------------------------------------------------------------- dữ liệu sounding nhỏ (U1.12)
@dataclass(frozen=True)
class SoundingData:
    """Parquet nhỏ trong thư mục tạm + bảng đối chiếu (mỗi dòng = một sounding, kèm lat/lon)."""

    root: Path
    df: pd.DataFrame  # cột: time, xco2 (float32), sounding_id, lat, lon, source, file_day, ...


# (nguồn, ngày của tệp, số sounding). OCO2: tháng 1 (2 ngày) và tháng 9 (3 ngày); GOSAT2: 1 ngày
# của tháng 9. Tổng 600 dòng, đủ để kiểm lọc/lấy mẫu mà test vẫn nhanh.
_DAYS = [
    ("oco2", date(2026, 1, 2), 100),
    ("oco2", date(2026, 1, 5), 100),
    ("oco2", date(2026, 9, 1), 100),
    ("oco2", date(2026, 9, 2), 100),
    ("oco2", date(2026, 9, 13), 100),
    ("gosat2", date(2026, 9, 2), 100),
]


def _make_day(source: str, day: date, n: int, seed: int) -> gpd.GeoDataFrame:
    rng = np.random.default_rng(seed)
    start = pd.Timestamp(day, tz="UTC") + pd.Timedelta(hours=5)
    times = start + pd.to_timedelta(np.sort(rng.integers(0, 3 * 3600, n)), unit="s")
    lat = np.round(rng.uniform(5, 25, n), 3)
    lon = np.round(rng.uniform(100, 118, n), 3)
    xco2 = np.round(rng.uniform(400, 430, n), 2).astype("float32")
    ids = (int(f"{day:%Y%m%d}") * 10**8 + np.arange(n)).astype("uint64")
    if source == "gosat2":
        ids = ids + np.uint64(5 * 10**7)  # id khác OCO2 cùng ngày
    gdf = gpd.GeoDataFrame(
        {
            "time": times,
            "xco2": xco2,
            "xco2_uncertainty": np.full(n, 0.5, dtype="float32"),
            "xco2_quality_flag": np.zeros(n, dtype="int8"),
            "sounding_id": ids,
        },
        geometry=gpd.points_from_xy(lon, lat),
        crs="EPSG:4326",
    )
    gdf["source"] = source
    gdf["version"] = "v11.3r"
    gdf["file_day"] = day.isoformat()
    gdf["params_hash"] = "testhash"
    return gdf


@pytest.fixture
def soundings(tmp_path) -> SoundingData:
    """Dữ liệu cố định (seed) theo bố cục thật `processed/soundings/source=…/year=…/month=…/part-*`.

    Có một sounding 23:59:59 của ngày trước nằm trong tệp 2026-09-01 (tháng 9) để kiểm "tháng
    theo ngày của tệp, không theo `time`"."""
    frames = []
    for i, (source, day, n) in enumerate(_DAYS):
        gdf = _make_day(source, day, n, seed=1000 + i)
        if source == "oco2" and day == date(2026, 9, 1):
            gdf.loc[0, "time"] = pd.Timestamp("2026-08-31 23:59:59", tz="UTC")
            gdf = gdf.sort_values("time").reset_index(drop=True)
        target = tmp_path / paths.soundings_parquet(source, day)
        target.parent.mkdir(parents=True, exist_ok=True)
        gdf.to_parquet(target, index=False)
        frames.append(gdf)
    all_ = pd.concat(frames, ignore_index=True)
    all_["lat"] = all_.geometry.y
    all_["lon"] = all_.geometry.x
    return SoundingData(tmp_path, pd.DataFrame(all_.drop(columns="geometry")))


@pytest.fixture
def lake(soundings):
    lk = Lake(root=soundings.root)
    yield lk
    lk.close()


@pytest.fixture
async def lake_client(make_client, dead_engine, lake):
    """Client với kho sounding cục bộ (không cần Docker); Postgres "tắt"."""
    async with make_client(engine=dead_engine, lake=lake) as client:
        yield client
