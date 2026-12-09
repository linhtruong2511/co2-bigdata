"""build_month trên S3 (bucket tmp) + Postgres tạm: COG, hàng products, idempotent."""

from __future__ import annotations

import uuid
from datetime import date

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

from co2.ml import product
from co2.ml.idw import IDWParams
from co2.storage import cog_io, get_filesystem, paths, zarr_io

pytestmark = pytest.mark.integration


@pytest.fixture
def tmp_paths(monkeypatch):
    """Chuyển lưới tháng và COG sang bucket tmp để không đụng dữ liệu thật."""
    root = f"tmp/test_ml/{uuid.uuid4().hex}"
    monkeypatch.setattr(
        paths, "grid_xco2_monthly_zarr", lambda res, source="oco2": f"{root}/m.zarr"
    )
    monkeypatch.setattr(
        paths, "xco2_monthly_cog", lambda y, m, model: f"{root}/x_{y}{m:02d}_{model}.tif"
    )
    monkeypatch.setattr(
        paths, "xco2_unc_monthly_cog", lambda y, m, model: f"{root}/u_{y}{m:02d}_{model}.tif"
    )
    yield root
    fs = get_filesystem()
    fs.invalidate_cache()
    if fs.exists(root):
        fs.rm(root, recursive=True)


@pytest.fixture
def monthly_store(tmp_paths):
    lat = 8.05 + 0.1 * np.arange(20)
    lon = 105.05 + 0.1 * np.arange(25)
    times = pd.to_datetime(["2026-01-01", "2026-02-01"])
    path = f"{tmp_paths}/m.zarr"
    zarr_io.create_grid_store(
        path,
        time=times,
        lat=lat,
        lon=lon,
        variables={"xco2_mean": "f4", "xco2_unc_mean": "f4", "n_obs": "i4", "n_days": "i4"},
    )
    mean = np.full((20, 25), np.nan, "f4")
    unc = np.full((20, 25), np.nan, "f4")
    n = np.zeros((20, 25), "i4")
    for ix in (3, 20):
        mean[:, ix], unc[:, ix], n[:, ix] = 410 + 0.1 * np.arange(20), 0.5, 4
    zarr_io.write_grid_day(
        path, date(2026, 1, 1), {"xco2_mean": mean, "xco2_unc_mean": unc, "n_obs": n}
    )
    return path  # tháng 2 để trống


def _rows(engine):
    with engine.connect() as c:
        return c.execute(
            text(
                "SELECT product_type, model_name, model_version, object_key, stats FROM products ORDER BY 1"
            )
        ).all()


def test_build_month_writes_cogs_and_products_idempotently(migrated, monthly_store):
    params = IDWParams(max_distance_km=500)
    r = product.build_month(2026, 1, params=params, cv=True, min_cells=10, engine=migrated)
    assert r.status == "written" and r.n_observed_cells == 40 and r.cv is not None

    mean = cog_io.read_cog(r.object_key)
    unc = cog_io.read_cog(r.unc_object_key)
    assert mean.shape == (20, 25) and np.isfinite(mean.values).all()
    assert mean.attrs["model_version"] == product.MODEL_VERSION
    assert unc.attrs["variable"] == "xco2_uncertainty"

    rows = _rows(migrated)
    assert [x.product_type for x in rows] == ["xco2_monthly", "xco2_unc_monthly"]
    assert rows[0].model_name == "idw" and rows[0].stats["params"]["k"] == params.k
    assert rows[0].stats["cv_block"]["n"] > 0

    product.build_month(2026, 1, params=params, min_cells=10, engine=migrated)  # chạy lại
    assert len(_rows(migrated)) == 2


def test_dry_run_writes_nothing(migrated, monthly_store, tmp_paths):
    r = product.build_month(2026, 1, dry_run=True, min_cells=10, engine=migrated)
    assert r.status == "dry_run"
    assert _rows(migrated) == []
    fs = get_filesystem()
    fs.invalidate_cache()
    assert not fs.exists(r.object_key)


def test_empty_or_missing_month_is_no_data(migrated, monthly_store):
    assert (
        product.build_month(2026, 2, engine=migrated).status == "no_data"
    )  # có trục, chưa có dữ liệu
    assert product.build_month(2030, 5, engine=migrated).status == "no_data"  # ngoài trục
    assert _rows(migrated) == []


def test_too_sparse_month_is_skipped(migrated, monthly_store):
    r = product.build_month(2026, 1, engine=migrated)  # 40 ô < ngưỡng mặc định
    assert r.status == "too_sparse" and r.n_observed_cells == 40
    assert _rows(migrated) == []


def test_missing_store_raises(migrated, tmp_paths):
    with pytest.raises(FileNotFoundError):
        product.build_month(2026, 1, engine=migrated)
