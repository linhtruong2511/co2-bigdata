"""Test tích hợp Zarr trên S3 thật (bucket tmp). Cần `docker compose up -d` trong deploy/."""

import uuid
from datetime import date

import numpy as np
import pandas as pd
import pytest

from co2.storage import get_filesystem, zarr_io

pytestmark = pytest.mark.integration

DAYS = pd.date_range("2024-01-01", periods=5, freq="D")
LAT = np.linspace(8.0, 9.0, 6)
LON = np.linspace(105.0, 106.5, 8)
VARS = {"xco2_mean": "float32", "n_obs": "int32"}
SHAPE = (len(LAT), len(LON))


@pytest.fixture
def store():
    path = f"tmp/test_zarr/{uuid.uuid4().hex}/grid.zarr"
    yield path
    fs = get_filesystem()
    fs.invalidate_cache()
    if fs.exists(path):
        fs.rm(path, recursive=True)


def make(path, **overrides):
    kw = {
        "time": DAYS,
        "lat": LAT,
        "lon": LON,
        "variables": VARS,
        "attrs": {"source": "oco2", "product_version": "v11.2r"},
        "var_attrs": {"xco2_mean": {"units": "ppm"}},
        "chunk_yx": (4, 4),
    }
    return zarr_io.create_grid_store(path, **(kw | overrides))


def day_data(value, n=3):
    return {
        "xco2_mean": np.full(SHAPE, value, dtype="float64"),  # float64 → float32 được phép
        "n_obs": np.full(SHAPE, n, dtype="int32"),
    }


def test_create_empty_store(store):
    assert not zarr_io.store_exists(store)
    assert make(store) is True
    assert zarr_io.store_exists(store)

    ds = zarr_io.open_grid(store)
    try:
        assert ds.sizes == {"time": 5, "lat": 6, "lon": 8}
        assert ds.attrs["source"] == "oco2" and ds.attrs["product_version"] == "v11.2r"
        assert ds["xco2_mean"].attrs["units"] == "ppm"
        assert ds["xco2_mean"].dtype == np.float32 and ds["n_obs"].dtype == np.int32
        # chưa ghi gì: số thực = NaN, số nguyên = 0
        assert np.isnan(ds["xco2_mean"].values).all()
        assert (ds["n_obs"].values == 0).all()
    finally:
        ds.close()


def test_chunk_is_one_day(store):
    make(store)
    ds = zarr_io.open_grid(store)
    try:
        assert ds["xco2_mean"].encoding["chunks"] == (1, 4, 4)
    finally:
        ds.close()


def test_write_one_day_leaves_others_untouched(store):
    make(store)
    zarr_io.write_grid_day(store, date(2024, 1, 3), day_data(410.5, n=7))

    ds = zarr_io.open_grid(store).load()
    assert (ds["xco2_mean"].sel(time="2024-01-03") == np.float32(410.5)).all()
    assert (ds["n_obs"].sel(time="2024-01-03") == 7).all()
    for other in ["2024-01-01", "2024-01-02", "2024-01-04", "2024-01-05"]:
        assert np.isnan(ds["xco2_mean"].sel(time=other).values).all()
        assert (ds["n_obs"].sel(time=other) == 0).all()


def test_rewrite_same_day_is_idempotent(store):
    make(store)
    zarr_io.write_grid_day(store, date(2024, 1, 2), day_data(410.0))
    zarr_io.write_grid_day(store, date(2024, 1, 4), day_data(412.0))
    zarr_io.write_grid_day(store, date(2024, 1, 2), day_data(410.0))  # chạy lại y hệt

    ds = zarr_io.open_grid(store).load()
    assert (ds["xco2_mean"].sel(time="2024-01-02") == 410.0).all()
    assert (ds["xco2_mean"].sel(time="2024-01-04") == 412.0).all()

    zarr_io.write_grid_day(store, date(2024, 1, 2), day_data(999.0))  # ghi đè giá trị mới
    ds = zarr_io.open_grid(store).load()
    assert (ds["xco2_mean"].sel(time="2024-01-02") == 999.0).all()
    assert (ds["xco2_mean"].sel(time="2024-01-04") == 412.0).all()  # ngày khác giữ nguyên


def test_partial_variables_allowed(store):
    make(store)
    zarr_io.write_grid_day(store, date(2024, 1, 1), day_data(410.0, n=5))
    zarr_io.write_grid_day(store, date(2024, 1, 1), {"n_obs": np.full(SHAPE, 9, "int32")})
    ds = zarr_io.open_grid(store).load()
    assert (ds["n_obs"].sel(time="2024-01-01") == 9).all()
    assert (ds["xco2_mean"].sel(time="2024-01-01") == 410.0).all()  # biến không ghi giữ nguyên


def test_create_again_does_not_overwrite(store):
    make(store)
    zarr_io.write_grid_day(store, date(2024, 1, 1), day_data(410.0))
    assert make(store) is False  # đã có → không tạo lại
    ds = zarr_io.open_grid(store).load()
    assert (ds["xco2_mean"].sel(time="2024-01-01") == 410.0).all()  # dữ liệu còn nguyên


@pytest.mark.parametrize(
    "override",
    [
        {"lat": LAT + 0.5},
        {"lon": LON[:-1]},
        {"time": DAYS[:3]},
        {"variables": {"xco2_mean": "float32"}},
        {"variables": {"xco2_mean": "float64", "n_obs": "int32"}},
    ],
    ids=["lat", "lon", "time", "bien", "dtype"],
)
def test_create_existing_with_different_grid_fails(store, override):
    make(store)
    with pytest.raises(ValueError):
        make(store, **override)


def test_write_rejects_bad_input(store):
    make(store)
    with pytest.raises(ValueError, match="ngoài trục"):
        zarr_io.write_grid_day(store, date(2025, 1, 1), day_data(1.0))
    with pytest.raises(ValueError, match="shape"):
        zarr_io.write_grid_day(store, date(2024, 1, 1), {"n_obs": np.zeros((2, 2), "int32")})
    with pytest.raises(ValueError, match="không có trong"):
        zarr_io.write_grid_day(store, date(2024, 1, 1), {"lạ": np.zeros(SHAPE)})
    with pytest.raises(ValueError):
        zarr_io.write_grid_day(store, date(2024, 1, 1), {})
    with pytest.raises(TypeError):  # float → int bị chặn, tránh mất dữ liệu âm thầm
        zarr_io.write_grid_day(store, date(2024, 1, 1), {"n_obs": np.full(SHAPE, 1.5)})


@pytest.mark.parametrize(
    "bad",
    [
        {"time": []},
        {"time": [DAYS[1], DAYS[0]]},
        {"time": pd.date_range("2024-01-01 06:00", periods=3, freq="D")},
        {"variables": {}},
        {"variables": {"s": "U5"}},
    ],
    ids=["rong", "khong-tang", "khong-phai-ngay", "khong-bien", "dtype-chuoi"],
)
def test_create_rejects_bad_axes(store, bad):
    with pytest.raises(ValueError):
        make(store, **bad)
    assert not zarr_io.store_exists(store)
