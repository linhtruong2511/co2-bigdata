"""Writer: Zarr lưới ngày + GeoParquet sounding mỗi ngày một tệp, trên S3 thật (tiền tố tạm)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest

from co2.processing import Params, grid_day
from co2.processing.writer import (
    DEFAULT_LAYOUT,
    Layout,
    init_grid_store,
    write_grid_day,
    write_soundings_day,
)
from co2.storage import get_filesystem, paths, zarr_io
from co2.storage.parquet_io import read_geoparquet, read_geoparquet_dir

P = Params(aoi=(100.0, 5.0, 102.0, 7.0), res_deg=0.5)  # lưới 4x4 cho nhanh


def soundings(n=3, *, t0="2026-01-05 03:00", base=420.0):
    t = pd.date_range(t0, periods=n, freq="min", tz="UTC")
    return pd.DataFrame(
        {
            "time": t,
            "lat": np.linspace(5.1, 6.9, n).astype("f4"),
            "lon": np.linspace(100.1, 101.9, n).astype("f4"),
            "xco2": base + np.arange(n, dtype="f4"),
            "xco2_uncertainty": np.full(n, 0.5, "f4"),
            "xco2_quality_flag": np.zeros(n, "i1"),
        }
    )


def _read(layout, day=date(2026, 1, 5)):
    """Tệp sounding của một ngày."""
    return read_geoparquet(layout.soundings("oco2", day))


def _read_month(layout, year=2026, month=1):
    """Gộp mọi tệp ngày của một tháng."""
    return read_geoparquet_dir(layout.soundings_month("oco2", year, month))


def _exists(path):
    fs = get_filesystem()
    fs.invalidate_cache()
    return fs.exists(path)


# --- Layout (không cần hạ tầng) -----------------------------------------------------------------


def test_default_layout_equals_storage_paths():
    assert DEFAULT_LAYOUT.grid_zarr(0.1) == paths.grid_xco2_zarr(0.1)
    d = date(2026, 1, 5)
    assert DEFAULT_LAYOUT.soundings("oco2", d) == paths.soundings_parquet("oco2", d)
    assert DEFAULT_LAYOUT.soundings_month("oco2", 2026, 1) == (
        paths.soundings_month_dir("oco2", 2026, 1)
    )


def test_custom_layout_rebases_only_the_prefix():
    lo = Layout(prefix="processed/_x")
    assert lo.grid_zarr(0.1) == "processed/_x/grid/xco2_daily_0p1deg.zarr"
    assert lo.soundings("oco2", date(2026, 1, 5)) == (
        "processed/_x/soundings/source=oco2/year=2026/month=01/part-20260105.parquet"
    )
    assert lo.soundings_month("oco2", 2026, 1) == (
        "processed/_x/soundings/source=oco2/year=2026/month=01"
    )


def test_layout_separates_zarr_by_source():
    lay = Layout("processed")
    assert lay.grid_zarr(0.1) == "processed/grid/xco2_daily_0p1deg.zarr"
    assert lay.grid_zarr(0.1, source="oco2") == "processed/grid/xco2_daily_0p1deg.zarr"
    assert lay.grid_zarr(0.1, source="gosat2") == "processed/grid/gosat2/xco2_daily_0p1deg.zarr"
    assert (
        lay.grid_monthly_zarr(0.1, source="gosat2")
        == "processed/grid/gosat2/xco2_monthly_0p1deg.zarr"
    )
    assert lay.grid_monthly_zarr(0.1) == "processed/grid/xco2_monthly_0p1deg.zarr"


# --- Zarr --------------------------------------------------------------------------------------


@pytest.mark.integration
def test_gosat2_grid_store_is_separate_from_oco2(layout):
    p_g = init_grid_store(P, source="gosat2", version=None, layout=layout)
    p_o = init_grid_store(P, layout=layout)
    assert p_g == layout.grid_zarr(0.5, source="gosat2") and p_g != p_o
    write_grid_day(P, date(2026, 1, 5), grid_day(soundings(), P), source="gosat2", layout=layout)

    g = zarr_io.open_grid(p_g)
    o = zarr_io.open_grid(p_o)
    try:
        assert g.attrs["source"] == "gosat2" and g.attrs["product_version"] == "multi"
        assert int(g.sel(time="2026-01-05")["n_obs"].sum()) == 3
        assert int(o.sel(time="2026-01-05")["n_obs"].sum()) == 0  # lưới OCO-2 không bị ghi
    finally:
        g.close()
        o.close()


@pytest.mark.integration
def test_init_store_is_idempotent_and_has_trace_attrs(layout):
    path = init_grid_store(P, layout=layout)
    assert path == layout.grid_zarr(0.5)
    init_grid_store(P, layout=layout)  # gọi lại: không lỗi, không ghi đè
    ds = zarr_io.open_grid(path)
    try:
        assert ds.attrs["source"] == "oco2" and ds.attrs["product_version"] == "11.3r"
        assert ds.attrs["aoi_west_south_east_north"] == [100.0, 5.0, 102.0, 7.0]
        assert ds.sizes["lat"] == 4 and ds.sizes["lon"] == 4
        assert str(ds["time"].values[0])[:10] == "2014-09-01"
        assert ds["n_obs"].dtype == np.int32 and ds["xco2_mean"].dtype == np.float32
    finally:
        ds.close()


@pytest.mark.integration
def test_init_store_rejects_same_path_with_different_grid(layout):
    init_grid_store(P, layout=layout)
    init_grid_store(Params(aoi=P.aoi, res_deg=0.25), layout=layout)  # đường dẫn khác: store riêng
    bad = Params(aoi=(100.0, 5.0, 104.0, 7.0), res_deg=0.5)  # cùng đường dẫn, khác lưới
    with pytest.raises(ValueError):
        init_grid_store(bad, layout=layout)


@pytest.mark.integration
def test_write_grid_day_overwrites_only_that_day(layout):
    path = init_grid_store(P, layout=layout)
    write_grid_day(P, date(2026, 1, 5), grid_day(soundings(), P), layout=layout)
    write_grid_day(P, date(2026, 1, 6), grid_day(soundings(base=430.0), P), layout=layout)
    write_grid_day(P, date(2026, 1, 5), grid_day(soundings(2, base=410.0), P), layout=layout)

    ds = zarr_io.open_grid(path)
    try:
        d5 = ds.sel(time="2026-01-05").load()
        d6 = ds.sel(time="2026-01-06").load()
        d7 = ds.sel(time="2026-01-07").load()
        assert int(d5["n_obs"].sum()) == 2
        assert np.nanmin(d5["xco2_mean"].values) == pytest.approx(410.0)
        assert int(d6["n_obs"].sum()) == 3  # ngày khác không bị ảnh hưởng
        assert int(d7["n_obs"].sum()) == 0 and np.isnan(d7["xco2_mean"].values).all()  # chưa ghi
    finally:
        ds.close()


@pytest.mark.integration
def test_write_empty_grid_day_clears_old_values(layout):
    init_grid_store(P, layout=layout)
    write_grid_day(P, date(2026, 1, 5), grid_day(soundings(), P), layout=layout)
    write_grid_day(P, date(2026, 1, 5), grid_day(soundings(0), P), layout=layout)
    ds = zarr_io.open_grid(layout.grid_zarr(0.5))
    try:
        assert int(ds.sel(time="2026-01-05")["n_obs"].sum()) == 0
    finally:
        ds.close()


@pytest.mark.integration
def test_write_grid_day_outside_time_axis_raises(layout):
    init_grid_store(P, layout=layout)
    with pytest.raises(ValueError):
        write_grid_day(P, date(2010, 1, 1), grid_day(soundings(), P), layout=layout)


# --- GeoParquet mỗi ngày một tệp ---------------------------------------------------------------------

pq = pytest.mark.integration


@pq
def test_soundings_written_with_geometry_and_trace_columns(layout):
    n = write_soundings_day(soundings(3), day=date(2026, 1, 5), params=P, layout=layout)
    assert n == 3
    g = _read(layout)
    assert isinstance(g, gpd.GeoDataFrame) and g.crs.to_epsg() == 4326 and len(g) == 3
    assert set(g["file_day"]) == {"2026-01-05"} and set(g["source"]) == {"oco2"}
    assert set(g["version"]) == {"11.3r"} and set(g["params_hash"]) == {P.hash()}
    assert "lat" not in g.columns and "lon" not in g.columns
    assert g.geometry.x.between(100, 102).all() and g.geometry.y.between(5, 7).all()


@pq
def test_each_day_is_its_own_file_and_rerun_is_idempotent(layout):
    d5, d6 = date(2026, 1, 5), date(2026, 1, 6)
    write_soundings_day(soundings(3), day=d5, params=P, layout=layout)
    write_soundings_day(soundings(4, t0="2026-01-06 03:00"), day=d6, params=P, layout=layout)
    assert len(_read(layout, d5)) == 3 and len(_read(layout, d6)) == 4
    fs = get_filesystem()
    fs.invalidate_cache()
    files = sorted(f for f in fs.find(layout.prefix) if f.endswith(".parquet"))
    assert [f.rsplit("/", 1)[1] for f in files] == [
        "part-20260105.parquet",
        "part-20260106.parquet",
    ]

    # chạy lại ngày 5 với dữ liệu khác: chỉ thay tệp của ngày 5, ngày 6 không đổi
    before6 = _read(layout, d6)
    write_soundings_day(soundings(2, base=400.0), day=d5, params=P, layout=layout)
    g5 = _read(layout, d5)
    assert len(g5) == 2 and g5["xco2"].min() == pytest.approx(400.0)
    assert _read(layout, d6)["time"].tolist() == before6["time"].tolist()

    # chạy lại y hệt: không đổi gì, không sinh dòng/tệp trùng
    write_soundings_day(soundings(2, base=400.0), day=d5, params=P, layout=layout)
    again = _read(layout, d5)
    assert len(again) == 2 and again["time"].tolist() == g5["time"].tolist()
    fs.invalidate_cache()
    assert len([f for f in fs.find(layout.prefix) if f.endswith(".parquet")]) == 2


@pq
def test_months_go_to_separate_directories(layout):
    write_soundings_day(soundings(2), day=date(2026, 1, 31), params=P, layout=layout)
    write_soundings_day(
        soundings(2, t0="2026-02-01 03:00"), day=date(2026, 2, 1), params=P, layout=layout
    )
    assert len(_read_month(layout, 2026, 1)) == 2 and len(_read_month(layout, 2026, 2)) == 2


@pq
def test_month_follows_file_day_not_sounding_time(layout):
    # Tệp ngày 01-02-2026 có sounding 23:59:59 ngày 31-01: phải nằm ở tháng 2, file_day 2026-02-01
    df = soundings(2, t0="2026-01-31 23:59:59")
    write_soundings_day(df, day=date(2026, 2, 1), params=P, layout=layout)
    assert len(_read_month(layout, 2026, 2)) == 2
    assert not _exists(layout.soundings("oco2", date(2026, 1, 31)))
    # chạy lại ngày đó: ghi đè tệp, không nhân đôi
    write_soundings_day(df, day=date(2026, 2, 1), params=P, layout=layout)
    assert len(_read_month(layout, 2026, 2)) == 2


@pq
def test_empty_day_removes_only_that_days_file(layout):
    d5, d6 = date(2026, 1, 5), date(2026, 1, 6)
    write_soundings_day(soundings(3), day=d5, params=P, layout=layout)
    write_soundings_day(soundings(2, t0="2026-01-06 03:00"), day=d6, params=P, layout=layout)

    assert write_soundings_day(soundings(0), day=d5, params=P, layout=layout) == 0
    assert not _exists(layout.soundings("oco2", d5))
    assert set(_read_month(layout)["file_day"]) == {"2026-01-06"}  # ngày 6 còn nguyên

    write_soundings_day(soundings(0), day=d6, params=P, layout=layout)
    assert not _exists(layout.soundings("oco2", d6))


@pq
def test_empty_day_with_no_existing_file_writes_nothing(layout):
    assert write_soundings_day(soundings(0), day=date(2026, 1, 5), params=P, layout=layout) == 0
    assert not _exists(layout.soundings("oco2", date(2026, 1, 5)))


@pq
def test_optional_sounding_id_column_mixes_with_files_without_it(layout):
    a = soundings(2)
    a["sounding_id"] = np.array([1, 2], dtype="u8")
    write_soundings_day(a, day=date(2026, 1, 5), params=P, layout=layout)
    write_soundings_day(
        soundings(2, t0="2026-01-06 03:00"), day=date(2026, 1, 6), params=P, layout=layout
    )
    g = _read_month(layout)
    assert len(g) == 4 and "sounding_id" in g.columns


@pq
def test_rows_sorted_by_time_within_a_day(layout):
    df = soundings(3).iloc[::-1].reset_index(drop=True)  # đảo thứ tự đầu vào
    write_soundings_day(df, day=date(2026, 1, 5), params=P, layout=layout)
    g = _read(layout)
    assert g["time"].is_monotonic_increasing
    assert g["time"].iloc[0] == datetime(2026, 1, 5, 3, 0, tzinfo=UTC)
