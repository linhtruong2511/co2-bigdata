"""`/products`: danh mục (Postgres, schema tạm chỉ có bảng `products`) + bản đồ COG (S3, bucket tmp)."""

from __future__ import annotations

import uuid
from datetime import date

import numpy as np
import pytest
import xarray as xr
from sqlalchemy import insert, text

from co2.api.db import make_async_engine, make_sessionmaker
from co2.storage import cog_io, get_filesystem
from co2.storage.config import Settings
from co2.storage.models import Base, Product

pytestmark = [pytest.mark.anyio, pytest.mark.integration]

LAT = 8.05 + 0.1 * np.arange(20)
LON = 105.05 + 0.1 * np.arange(25)


@pytest.fixture
async def products_engine():
    """Schema tạm chỉ có `products` (cần PostGIS cho cột `bbox`)."""
    pg = Settings.from_env().postgres
    schema = f"co2_prtest_{uuid.uuid4().hex[:10]}"
    admin = make_async_engine(pg)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = make_async_engine(
        pg, connect_args={"server_settings": {"search_path": f"{schema},public"}}
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda c: Base.metadata.create_all(c, tables=[Product.__table__], checkfirst=False)
            )
            where = (
                await conn.execute(
                    text(
                        "SELECT n.nspname FROM pg_class c JOIN pg_namespace n "
                        "ON n.oid = c.relnamespace WHERE c.oid = to_regclass('products')"
                    )
                )
            ).scalar_one()
            assert where == schema, f"bảng products nằm ở {where!r}, không phải schema tạm"
        yield engine
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.dispose()


@pytest.fixture
def prefix():
    p = f"tmp/test_products_api/{uuid.uuid4().hex}"
    yield p
    fs = get_filesystem()
    fs.invalidate_cache()
    if fs.exists(p):
        fs.rm(p, recursive=True)


def _field(offset: float, hole: bool) -> xr.DataArray:
    arr = (offset + np.arange(20 * 25, dtype="float32").reshape(20, 25) / 100).astype("float32")
    if hole:
        arr[:, :5] = np.nan  # 5 cột đầu ngoài bán kính nội suy
    return xr.DataArray(arr, dims=("lat", "lon"), coords={"lat": LAT, "lon": LON})


@pytest.fixture
async def seeded(products_engine, prefix):
    """Tháng 2026-01: mean + unc (idw v1); tháng 2026-02: chỉ mean, COG không tồn tại."""
    mean_key, unc_key = f"{prefix}/x.tif", f"{prefix}/u.tif"
    cog_io.write_cog(mean_key, _field(410.0, True))
    cog_io.write_cog(unc_key, _field(0.5, True))
    rows = [
        ("xco2_monthly", date(2026, 1, 1), mean_key, "v1"),
        ("xco2_unc_monthly", date(2026, 1, 1), unc_key, "v1"),
        ("xco2_monthly", date(2026, 2, 1), f"{prefix}/missing.tif", "v1"),
        (
            "xco2_monthly",
            date(2026, 3, 1),
            mean_key,
            "v2",
        ),  # mô hình khác phiên bản: không có cặp unc
    ]
    async with make_sessionmaker(products_engine)() as s, s.begin():
        for ptype, t, key, ver in rows:
            await s.execute(
                insert(Product).values(
                    product_type=ptype,
                    time=t,
                    model_name="idw",
                    model_version=ver,
                    object_key=key,
                    resolution_deg=0.1,
                    stats={"source": "oco2", "n_observed_cells": 40},
                )
            )
    return products_engine


async def test_list_and_filters(make_client, seeded):
    async with make_client(engine=seeded) as c:
        r = await c.get("/api/v1/products")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 4
        assert [i["time"] for i in body["items"]] == sorted(i["time"] for i in body["items"])
        assert body["items"][0]["source"] == "oco2"

        r = await c.get("/api/v1/products", params={"product_type": "xco2_monthly"})
        assert r.json()["total"] == 3
        r = await c.get("/api/v1/products", params={"start": "2026-02-01", "end": "2026-02-28"})
        assert [i["time"] for i in r.json()["items"]] == ["2026-02-01"]
        r = await c.get("/api/v1/products", params={"source": "gosat2"})
        assert r.json()["total"] == 0
        r = await c.get("/api/v1/products", params={"limit": 1, "offset": 1})
        assert len(r.json()["items"]) == 1 and r.json()["total"] == 4
        r = await c.get("/api/v1/products", params={"start": "2026-02-01", "end": "2026-01-01"})
        assert r.status_code == 422


async def test_get_one_and_404(make_client, seeded):
    async with make_client(engine=seeded) as c:
        first = (await c.get("/api/v1/products")).json()["items"][0]
        r = await c.get(f"/api/v1/products/{first['id']}")
        assert r.status_code == 200 and r.json()["id"] == first["id"]
        assert (await c.get("/api/v1/products/999999")).status_code == 404


async def test_map_with_uncertainty(make_client, seeded):
    async with make_client(engine=seeded) as c:
        items = (await c.get("/api/v1/products", params={"product_type": "xco2_monthly"})).json()[
            "items"
        ]
        jan = next(i for i in items if i["time"] == "2026-01-01")
        r = await c.get(f"/api/v1/products/{jan['id']}/map")
        assert r.status_code == 200, r.text
        m = r.json()
        assert (m["n_lat"], m["n_lon"]) == (20, 25)
        assert m["res"] == pytest.approx(0.1)
        assert m["lat_min"] == pytest.approx(8.0) and m["lon_min"] == pytest.approx(105.0)
        assert m["vars"] == ["xco2", "xco2_unc"] and m["unc_product_id"] is not None
        assert m["n_cells"] == 20 * 20  # 5 cột NaN bị loại
        cells = m["cells"]
        assert all(len(cells[k]) == m["n_cells"] for k in ("i", "j", "xco2", "xco2_unc"))
        assert min(cells["j"]) == 5  # cột 0–4 là NaN
        # ô (0, 5): giá trị = 410 + 5/100
        k = next(n for n in range(m["n_cells"]) if cells["i"][n] == 0 and cells["j"][n] == 5)
        assert cells["xco2"][k] == pytest.approx(410.05, abs=1e-3)
        assert cells["xco2_unc"][k] == pytest.approx(0.55, abs=1e-3)


async def test_map_without_uncertainty_sibling(make_client, seeded):
    async with make_client(engine=seeded) as c:
        items = (await c.get("/api/v1/products", params={"product_type": "xco2_monthly"})).json()[
            "items"
        ]
        mar = next(i for i in items if i["time"] == "2026-03-01")
        m = (await c.get(f"/api/v1/products/{mar['id']}/map")).json()
        assert m["vars"] == ["xco2"] and m["unc_product_id"] is None
        assert "xco2_unc" not in m["cells"]


async def test_map_errors(make_client, seeded):
    async with make_client(engine=seeded) as c:
        items = (await c.get("/api/v1/products")).json()["items"]
        feb = next(i for i in items if i["time"] == "2026-02-01")
        assert (await c.get(f"/api/v1/products/{feb['id']}/map")).status_code == 404  # COG thiếu
        unc = next(i for i in items if i["product_type"] == "xco2_unc_monthly")
        assert (await c.get(f"/api/v1/products/{unc['id']}/map")).status_code == 422


async def test_requires_login(make_client, seeded):
    async with make_client(engine=seeded, authenticated=False) as c:
        assert (await c.get("/api/v1/products")).status_code == 401
