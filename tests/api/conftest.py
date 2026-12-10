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
        grid_store=None,
        partition_store=None,
        *,
        authenticated: bool = True,
    ):
        settings = settings or ApiSettings()
        if not settings.jwt_secret:
            settings = replace(settings, jwt_secret=TEST_JWT_SECRET)
        app = create_app(
            settings,
            engine=engine,
            lake=lake,
            airflow=airflow,
            grid_store=grid_store,
            partition_store=partition_store,
        )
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
    return await client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )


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


# ---------------------------------------------------------------- lưới ngày/tháng nhỏ (U3.5)
GRID_N_LAT, GRID_N_LON = 20, 30  # lưới con của AOI: 5–7°N × 100–103°E, ô 0,1°
GRID_RES = 0.1
GRID_VARS_DAILY = {
    "xco2_mean": "float32",
    "xco2_std": "float32",
    "n_obs": "int32",
    "xco2_unc_mean": "float32",
}
GRID_VARS_MONTHLY = {**GRID_VARS_DAILY, "n_days": "int32"}


@dataclass
class GridData:
    """Zarr ngày + tháng nhỏ trong thư mục tạm, kèm giá trị đã ghi để đối chiếu.

    ``cells[kind][ngày]`` = ``{(i, j): {biến: giá trị}}``."""

    root: Path
    cells: dict[str, dict[date, dict[tuple[int, int], dict[str, float]]]]

    def zarr(self, kind: str) -> Path:
        path = paths.grid_xco2_zarr() if kind == "daily" else paths.grid_xco2_monthly_zarr()
        return self.root / path

    def write(self, kind: str, day: date, cells: dict[tuple[int, int], dict[str, float]]) -> None:
        """Ghi (hoặc ghi đè) một thời điểm như `zarr_io.write_grid_day`: ô không có thì NaN/0."""
        import xarray as xr

        variables = GRID_VARS_DAILY if kind == "daily" else GRID_VARS_MONTHLY
        arrays = {}
        for name, dt in variables.items():
            fill = np.nan if np.dtype(dt).kind == "f" else 0
            arr = np.full((GRID_N_LAT, GRID_N_LON), fill, dtype=dt)
            for (i, j), vals in cells.items():
                arr[i, j] = vals[name]
            arrays[name] = (("time", "lat", "lon"), arr[None])
        store = self.zarr(kind)
        index = xr.open_zarr(store, consolidated=False)
        try:
            t = int(index.indexes["time"].get_loc(pd.Timestamp(day)))
        finally:
            index.close()
        xr.Dataset(arrays).to_zarr(store, region={"time": slice(t, t + 1)}, consolidated=False)
        self.cells[kind][day] = cells


def _cell(mean: float, n: int, std: float = 0.5, unc: float = 0.3, days: int = 1) -> dict:
    return {"xco2_mean": mean, "xco2_std": std, "n_obs": n, "xco2_unc_mean": unc, "n_days": days}


def _create_store(root: Path, kind: str) -> None:
    import dask.array as da
    import xarray as xr

    variables = GRID_VARS_DAILY if kind == "daily" else GRID_VARS_MONTHLY
    time_axis = pd.date_range("2026-01-01", "2026-12-31", freq="D" if kind == "daily" else "MS")
    lat = 5 + GRID_RES * (np.arange(GRID_N_LAT) + 0.5)
    lon = 100 + GRID_RES * (np.arange(GRID_N_LON) + 0.5)
    shape = (len(time_axis), GRID_N_LAT, GRID_N_LON)
    chunks = (1, GRID_N_LAT, GRID_N_LON)
    data = {
        name: (
            ("time", "lat", "lon"),
            da.full(shape, np.nan if np.dtype(dt).kind == "f" else 0, dtype=dt, chunks=chunks),
        )
        for name, dt in variables.items()
    }
    ds = xr.Dataset(
        data,
        coords={"time": time_axis, "lat": lat, "lon": lon},
        attrs={"source": "oco2", "product_version": "v11.3r", "resolution_deg": GRID_RES},
    )
    path = root / (paths.grid_xco2_zarr() if kind == "daily" else paths.grid_xco2_monthly_zarr())
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.to_zarr(path, mode="w-", compute=False, consolidated=False)


@pytest.fixture
def grid_data(tmp_path) -> GridData:
    """Lưới ngày: 01/09 (2 ô), 02/09 (ghi rồi **ghi đè thành rỗng**), 03/09 (2 ô, có ô góc tây-nam),
    05/09 (ô góc đông-bắc); 04/09 chưa ghi. Lưới tháng: 08/2026 (1 ô), 09/2026 (4 ô)."""
    gd = GridData(tmp_path, {"daily": {}, "monthly": {}})
    _create_store(tmp_path, "daily")
    _create_store(tmp_path, "monthly")
    d = date
    gd.write(
        "daily", d(2026, 9, 1), {(2, 3): _cell(420.5, 4), (10, 20): _cell(428.25, 7, 1.5, 0.6)}
    )
    gd.write("daily", d(2026, 9, 2), {(5, 5): _cell(410.0, 2)})
    gd.write("daily", d(2026, 9, 2), {})  # ghi đè thành rỗng: chunk phải biến mất khỏi `times`
    gd.write("daily", d(2026, 9, 3), {(2, 3): _cell(421.0, 2), (0, 0): _cell(415.125, 1, 0.0, 0.4)})
    gd.write("daily", d(2026, 9, 5), {(19, 29): _cell(430.0, 3)})
    gd.write("monthly", d(2026, 8, 1), {(1, 1): _cell(417.75, 9, days=3)})
    gd.write(
        "monthly",
        d(2026, 9, 1),
        {
            (2, 3): _cell(420.75, 6, 0.6, 0.3, days=2),
            (10, 20): _cell(428.25, 7, 1.5, 0.6),
            (0, 0): _cell(415.125, 1, 0.0, 0.4),
            (19, 29): _cell(430.0, 3),
        },
    )
    return gd


@pytest.fixture
def grid_store(grid_data):
    from co2.api.grid import GridStore

    store = GridStore(root=grid_data.root)
    yield store
    store.close()


@pytest.fixture
async def grid_client(make_client, dead_engine, grid_store):
    """Client với kho lưới cục bộ (không cần Docker); Postgres "tắt"."""
    async with make_client(engine=dead_engine, grid_store=grid_store) as client:
        yield client


# ---------------------------------------------------------------- kho dữ liệu (U2.1–U2.4)
@pytest.fixture(scope="module")
def _repo_schema():
    """Schema tạm chỉ có `raw_files` + `processing_runs`, dựng MỘT lần mỗi module (cần PostGIS để tạo
    kiểu `geometry`; `search_path` gồm `public` để kiểu này tìm được). Xóa schema khi module xong.
    Dựng bằng engine đồng bộ để không phụ thuộc phạm vi của `anyio_backend` (scope function)."""
    from co2.storage.db import make_engine
    from co2.storage.models import Base, ProcessingRun, RawFile

    pg = Settings.from_env().postgres
    schema = f"co2_repotest_{uuid.uuid4().hex[:10]}"
    admin = make_engine(pg)
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        with admin.begin() as conn:
            conn.execute(text(f'SET LOCAL search_path TO "{schema}", public'))
            # checkfirst=False: `public` nằm trong search_path (để thấy kiểu geometry) nên nếu bảng thật đã có
            # ở `public`, checkfirst sẽ bỏ qua việc tạo bảng tạm và test GHI VÀO BẢNG THẬT.
            Base.metadata.create_all(
                conn, tables=[RawFile.__table__, ProcessingRun.__table__], checkfirst=False
            )
        yield schema
    finally:
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        admin.dispose()


@pytest.fixture
async def repo_engine(_repo_schema):
    """Engine tới Postgres thật, trỏ vào schema tạm của module (`_repo_schema`); bảng được `TRUNCATE`
    trước mỗi test nên mỗi test thấy kho trống. Chỉ test `integration` dùng."""
    pg = Settings.from_env().postgres
    engine = make_async_engine(
        pg, connect_args={"server_settings": {"search_path": f"{_repo_schema},public"}}
    )
    try:
        async with engine.begin() as conn:
            # Chốt chặn: bảng mà các truy vấn của test sẽ thấy phải nằm trong schema tạm
            where = (
                await conn.execute(
                    text(
                        "SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE c.oid = to_regclass('raw_files')"
                    )
                )
            ).scalar_one()
            assert where == _repo_schema, (
                f"raw_files phân giải sang schema {where!r}, không phải schema tạm"
            )
            await conn.execute(text("TRUNCATE raw_files, processing_runs RESTART IDENTITY CASCADE"))
        yield engine
    finally:
        await engine.dispose()


# ---------------------------------------------------------------- trạm (U4.1)
@pytest.fixture
async def stations_engine():
    """Như `repo_engine` nhưng schema tạm chỉ có bảng `stations` (cần PostGIS cho cột `geom`)."""
    from co2.storage.models import Base, Station

    pg = Settings.from_env().postgres
    schema = f"co2_sttest_{uuid.uuid4().hex[:10]}"
    admin = make_async_engine(pg)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = make_async_engine(
        pg, connect_args={"server_settings": {"search_path": f"{schema},public"}}
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda c: Base.metadata.create_all(c, tables=[Station.__table__], checkfirst=False)
            )
            where = (
                await conn.execute(
                    text(
                        "SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE c.oid = to_regclass('stations')"
                    )
                )
            ).scalar_one()
            assert where == schema, (
                f"stations phân giải sang schema {where!r}, không phải schema tạm"
            )
        yield engine
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.dispose()


@dataclass
class StationData:
    """Số đo trạm `ST_A` (2025-01-01 00:00Z → 2025-04-10 23:00Z, theo giờ) đã ghi thành Parquet."""

    root: Path
    long: pd.DataFrame  # dạng dọc như Parquet thật


@pytest.fixture
def station_data(tmp_path) -> StationData:
    """Hai chỉ tiêu: `co` (qc_flag 0 trừ vài giờ cố ý 1 và 2) và `temperature` (luôn 0).

    `co` = 1000 + chỉ số giờ; giờ 5 có qc 2 (bị loại mặc định), giờ 7 có qc 1 (nghi ngờ)."""
    n = 100 * 24
    times = pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC")
    co_qc = np.zeros(n, dtype="int8")
    co_qc[5] = 2
    co_qc[7] = 1
    frames = [
        pd.DataFrame(
            {
                "time": times,
                "station_id": "ST_A",
                "parameter": "co",
                "value_raw": np.arange(n, dtype="float64") + 1000.0,
                "value": np.arange(n, dtype="float64") + 1000.0,
                "unit": "ug/m3",
                "qc_flag": co_qc,
            }
        ),
        pd.DataFrame(
            {
                "time": times,
                "station_id": "ST_A",
                "parameter": "temperature",
                "value_raw": 25.0,
                "value": 25.0,
                "unit": "degC",
                "qc_flag": np.zeros(n, dtype="int8"),
            }
        ),
    ]
    long = pd.concat(frames, ignore_index=True)
    target = tmp_path / paths.station_measurements_of("ST_A")
    target.parent.mkdir(parents=True, exist_ok=True)
    long.to_parquet(target, index=False)
    return StationData(tmp_path, long)


@pytest.fixture
def station_lake(station_data):
    lk = Lake(root=station_data.root)
    yield lk
    lk.close()


@pytest.fixture
async def station_client(make_client, stations_engine, station_lake):
    """Client với bảng `stations` tạm (Postgres thật) và số đo Parquet cục bộ."""
    async with make_client(engine=stations_engine, lake=station_lake) as client:
        yield client
