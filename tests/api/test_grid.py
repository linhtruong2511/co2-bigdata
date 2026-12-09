"""Test endpoint lưới ngày/tháng (U3.2–U3.5) trên Zarr nhỏ trong thư mục tạm (không cần Docker)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from co2.api import grid as grid_mod
from co2.api.grid import GridError, GridStore

pytestmark = pytest.mark.anyio

URL = "/api/v1/grid"


def column(body: dict, name: str) -> dict[tuple[int, int], float]:
    """{(i, j): giá trị} của một biến trong lát cắt."""
    c = body["cells"]
    return {(i, j): v for i, j, v in zip(c["i"], c["j"], c[name], strict=True)}


# ---------------------------------------------------------------- /grid/times (U3.2)
async def test_times_daily_lists_only_days_with_chunks(grid_client):
    r = await grid_client.get(f"{URL}/times", params={"kind": "daily"})
    assert r.status_code == 200
    body = r.json()
    # 02/09 đã ghi rồi ghi đè thành rỗng, 04/09 chưa ghi: đều không có chunk → không có trong danh sách
    assert body["times"] == ["2026-09-01", "2026-09-03", "2026-09-05"]
    assert body["first"] == "2026-09-01" and body["last"] == "2026-09-05"


async def test_times_monthly_uses_first_day_of_month(grid_client):
    body = (await grid_client.get(f"{URL}/times", params={"kind": "monthly"})).json()
    assert body["times"] == ["2026-08-01", "2026-09-01"]


async def test_times_rejects_unknown_kind(grid_client):
    assert (await grid_client.get(f"{URL}/times", params={"kind": "weekly"})).status_code == 422
    assert (await grid_client.get(f"{URL}/times")).status_code == 422


async def test_missing_store_is_empty_times_and_404_slice(make_client, dead_engine, tmp_path):
    store = GridStore(root=tmp_path)  # thư mục trống: M4 chưa chạy
    async with make_client(engine=dead_engine, grid_store=store) as c:
        body = (await c.get(f"{URL}/times", params={"kind": "daily"})).json()
        assert body == {"kind": "daily", "times": [], "first": None, "last": None}
        assert (await c.get(f"{URL}/daily/2026-09-01")).status_code == 404
        assert (await c.get(f"{URL}/daily/point", params={"lat": 6, "lon": 101})).status_code == 404


def test_times_cache_refreshes_after_ttl(grid_data):
    now = [0.0]
    store = GridStore(root=grid_data.root, ttl_s=60, clock=lambda: now[0])
    try:
        assert len(store.times("daily")) == 3
        grid_data.write(
            "daily",
            date(2026, 9, 6),
            {(1, 1): {"xco2_mean": 400.0, "xco2_std": 0.0, "n_obs": 1, "xco2_unc_mean": 0.1}},
        )
        assert len(store.times("daily")) == 3  # còn trong cache
        now[0] = 61
        assert store.times("daily")[-1] == date(2026, 9, 6)
    finally:
        store.close()


def test_times_refuses_store_whose_time_chunks_are_not_single_steps(tmp_path):
    """`times()` suy ngày từ chỉ số chunk nên chỉ đúng khi mỗi chunk thời gian là một mốc (xem docstring)."""
    import dask.array as da
    import pandas as pd
    import xarray as xr

    from co2.storage import paths

    ds = xr.Dataset(
        {"n_obs": (("time", "lat", "lon"), da.zeros((10, 4, 4), dtype="int32", chunks=(5, 4, 4)))},
        coords={
            "time": pd.date_range("2026-01-01", periods=10),
            "lat": np.arange(4.0),
            "lon": np.arange(4.0),
        },
    )
    path = tmp_path / paths.grid_xco2_zarr()
    path.parent.mkdir(parents=True)
    ds.to_zarr(path, mode="w-", consolidated=False)
    store = GridStore(root=tmp_path)
    try:
        with pytest.raises(GridError, match="chunk thời gian"):
            store.times("daily")
    finally:
        store.close()


def test_times_with_several_spatial_chunks_per_time_step(tmp_path):
    """Lưới lớn hơn một chunk không gian: một mốc có nhiều tệp chunk nhưng vẫn là MỘT mốc."""
    import dask.array as da
    import pandas as pd
    import xarray as xr

    from co2.storage import paths

    ds = xr.Dataset(
        {"n_obs": (("time", "lat", "lon"), da.zeros((6, 8, 8), dtype="int32", chunks=(1, 4, 4)))},
        coords={
            "time": pd.date_range("2026-01-01", periods=6),
            "lat": np.arange(8.0),
            "lon": np.arange(8.0),
        },
    )
    path = tmp_path / paths.grid_xco2_zarr()
    path.parent.mkdir(parents=True)
    ds.to_zarr(path, mode="w-", consolidated=False, compute=False)
    xr.Dataset({"n_obs": (("time", "lat", "lon"), np.ones((1, 8, 8), "int32"))}).to_zarr(
        path, region={"time": slice(2, 3)}, consolidated=False
    )
    store = GridStore(root=tmp_path)
    try:
        assert store.times("daily") == (date(2026, 1, 3),)
    finally:
        store.close()


# ---------------------------------------------------------------- /grid/{kind}/{time} (U3.3)
async def test_slice_matches_what_was_written(grid_client, grid_data):
    r = await grid_client.get(f"{URL}/daily/2026-09-01")
    assert r.status_code == 200
    body = r.json()
    written = grid_data.cells["daily"][date(2026, 9, 1)]
    assert body["n_cells"] == len(written) == 2
    assert set(body["vars"]) == {"xco2_mean", "xco2_std", "n_obs", "xco2_unc_mean"}
    for name in body["vars"]:
        assert column(body, name) == {ij: pytest.approx(v[name]) for ij, v in written.items()}


async def test_slice_geometry_uses_cell_edges_not_centers(grid_client):
    body = (await grid_client.get(f"{URL}/daily/2026-09-01")).json()
    # lat/lon trong Zarr là TÂM ô (5.05, 100.05); lat_min/lon_min phải là CẠNH nam/tây của ô (0, 0)
    assert body["lat_min"] == 5.0 and body["lon_min"] == 100.0
    assert body["res"] == body["resolution_deg"] == 0.1
    assert (body["n_lat"], body["n_lon"]) == (20, 30)
    assert body["source"] == "oco2" and body["product_version"] == "v11.3r"


async def test_slice_cells_are_columnar_row_major(grid_client):
    body = (await grid_client.get(f"{URL}/daily/2026-09-03")).json()
    assert list(body["cells"]) == ["i", "j", *body["vars"]]
    # hàng 0 (cực nam) trước hàng 2; (i, j) tăng dần theo hàng rồi cột
    assert list(zip(body["cells"]["i"], body["cells"]["j"], strict=True)) == [(0, 0), (2, 3)]


async def test_slice_values_are_rounded_not_float32_noise(grid_client, grid_data, grid_store):
    cell = {"xco2_mean": 426.57, "xco2_std": 1.13, "n_obs": 5, "xco2_unc_mean": 0.41}
    grid_data.write("daily", date(2026, 9, 7), {(4, 4): cell})
    now = grid_store._clock() + 1000  # vượt TTL để danh sách thời điểm đọc lại
    grid_store._clock = lambda: now
    body = (await grid_client.get(f"{URL}/daily/2026-09-07")).json()
    # float32 không biểu diễn đúng 426.57 (426.5700073...), JSON phải là 426.57
    assert body["cells"]["xco2_mean"] == [426.57]
    assert body["cells"]["xco2_std"] == [1.13]


async def test_slice_vars_filter(grid_client):
    body = (
        await grid_client.get(f"{URL}/daily/2026-09-01", params={"vars": "xco2_mean,n_obs"})
    ).json()
    assert body["vars"] == ["xco2_mean", "n_obs"]
    assert list(body["cells"]) == ["i", "j", "xco2_mean", "n_obs"]
    # n_obs dùng để lọc ô nhưng không bị lộ ra khi không được yêu cầu
    only = (await grid_client.get(f"{URL}/daily/2026-09-01", params={"vars": "xco2_mean"})).json()
    assert list(only["cells"]) == ["i", "j", "xco2_mean"] and only["n_cells"] == 2


async def test_slice_unknown_var_is_422_and_n_days_is_monthly_only(grid_client):
    assert (
        await grid_client.get(f"{URL}/daily/2026-09-01", params={"vars": "nope"})
    ).status_code == 422
    assert (
        await grid_client.get(f"{URL}/daily/2026-09-01", params={"vars": "n_days"})
    ).status_code == 422
    r = await grid_client.get(f"{URL}/monthly/2026-09", params={"vars": "n_days"})
    assert r.status_code == 200
    assert column(r.json(), "n_days")[(2, 3)] == 2


async def test_slice_monthly_accepts_both_time_forms(grid_client):
    a = (await grid_client.get(f"{URL}/monthly/2026-09")).json()
    b = (await grid_client.get(f"{URL}/monthly/2026-09-01")).json()
    assert a == b and a["time"] == "2026-09-01" and a["n_cells"] == 4


@pytest.mark.parametrize(
    ("kind", "text"),
    [("monthly", "2026-09-15"), ("daily", "2026-9-1"), ("daily", "abc"), ("monthly", "2026-13")],
)
async def test_slice_bad_time_is_422(grid_client, kind, text):
    assert (await grid_client.get(f"{URL}/{kind}/{text}")).status_code == 422


async def test_slice_without_data_is_404(grid_client):
    assert (await grid_client.get(f"{URL}/daily/2026-09-02")).status_code == 404  # đã ghi đè rỗng
    assert (await grid_client.get(f"{URL}/daily/2026-09-04")).status_code == 404  # chưa ghi
    assert (await grid_client.get(f"{URL}/monthly/2026-07")).status_code == 404


async def test_slice_has_no_nan_in_json(grid_client):
    # JSON hợp lệ và không có NaN: mọi ô được trả đều có n_obs > 0 nên mọi biến đều có giá trị
    r = await grid_client.get(f"{URL}/monthly/2026-09")
    assert "NaN" not in r.text
    assert all(v is not None for col in r.json()["cells"].values() for v in col)


# ---------------------------------------------------------------- /grid/{kind}/point (U3.4)
async def test_point_returns_only_times_where_cell_has_observations(grid_client):
    # ô (2, 3) có dữ liệu ngày 01/09 và 03/09, không có ngày 05/09
    r = await grid_client.get(f"{URL}/daily/point", params={"lat": 5.25, "lon": 100.35})
    assert r.status_code == 200
    body = r.json()
    assert (body["i"], body["j"]) == (2, 3)
    assert body["lat"] == 5.25 and body["lon"] == 100.35  # tâm ô
    assert body["time"] == ["2026-09-01", "2026-09-03"]
    assert body["series"]["xco2_mean"] == [420.5, 421.0]
    assert body["series"]["n_obs"] == [4, 2]
    assert body["n_scanned"] == 3 and body["n_points"] == 2


async def test_point_cell_edges_belong_to_the_cell_above_and_east(grid_client):
    # đúng cạnh nam/tây của ô (2, 3) → thuộc ô (2, 3); đúng biên bắc/đông của lưới → ô cuối
    a = (await grid_client.get(f"{URL}/daily/point", params={"lat": 5.2, "lon": 100.3})).json()
    assert (a["i"], a["j"]) == (2, 3)
    b = (await grid_client.get(f"{URL}/daily/point", params={"lat": 7.0, "lon": 103.0})).json()
    assert (b["i"], b["j"]) == (19, 29) and b["series"]["xco2_mean"] == [430.0]
    c = (await grid_client.get(f"{URL}/daily/point", params={"lat": 5.0, "lon": 100.0})).json()
    assert (c["i"], c["j"]) == (0, 0) and c["time"] == ["2026-09-03"]


@pytest.mark.parametrize(("lat", "lon"), [(4.99, 101), (7.01, 101), (6, 99.9), (6, 103.01)])
async def test_point_outside_grid_is_422(grid_client, lat, lon):
    r = await grid_client.get(f"{URL}/daily/point", params={"lat": lat, "lon": lon})
    assert r.status_code == 422


async def test_point_start_end_filter_and_vars(grid_client):
    r = await grid_client.get(
        f"{URL}/daily/point",
        params={
            "lat": 5.25,
            "lon": 100.35,
            "start": "2026-09-02",
            "end": "2026-09-30",
            "vars": "xco2_mean",
        },
    )
    body = r.json()
    assert body["time"] == ["2026-09-03"] and body["n_scanned"] == 2
    assert list(body["series"]) == ["xco2_mean"] and body["vars"] == ["xco2_mean"]
    bad = await grid_client.get(
        f"{URL}/daily/point",
        params={"lat": 5.25, "lon": 100.35, "start": "2026-09-30", "end": "2026-09-01"},
    )
    assert bad.status_code == 422


async def test_point_empty_range_is_empty_series(grid_client):
    r = await grid_client.get(
        f"{URL}/daily/point",
        params={"lat": 5.25, "lon": 100.35, "start": "2027-01-01", "end": "2027-12-31"},
    )
    body = r.json()
    assert r.status_code == 200 and body["time"] == [] and body["n_scanned"] == 0
    assert body["series"]["xco2_mean"] == []


async def test_point_monthly(grid_client):
    body = (
        await grid_client.get(f"{URL}/monthly/point", params={"lat": 5.15, "lon": 100.15})
    ).json()
    assert body["time"] == ["2026-08-01"] and body["series"]["n_days"] == [3]


async def test_point_range_limit(grid_client, monkeypatch):
    monkeypatch.setattr(grid_mod, "MAX_POINT_STEPS", 2)
    r = await grid_client.get(f"{URL}/daily/point", params={"lat": 5.25, "lon": 100.35})
    assert r.status_code == 422 and "thu hẹp" in r.json()["detail"]


async def test_point_route_is_not_swallowed_by_time_route(grid_client):
    # nếu `/{kind}/{time}` đứng trước thì "point" bị coi là thời điểm → 422 "không hợp lệ"
    r = await grid_client.get(f"{URL}/daily/point", params={"lat": 5.25, "lon": 100.35})
    assert r.status_code == 200


# ---------------------------------------------------------------- lỗi hạ tầng và vòng đời
async def test_storage_failure_is_503_without_leaking_details(grid_client, grid_store, monkeypatch):
    def boom():
        raise OSError("connect to http://secret-host:9000 failed key=AKIA123")

    monkeypatch.setattr(grid_store, "_fs", boom)
    r = await grid_client.get(f"{URL}/times", params={"kind": "daily"})
    assert r.status_code == 503
    assert "secret-host" not in r.text and "AKIA" not in r.text


def test_grid_error_is_raised_for_missing_config(monkeypatch):
    from co2.storage.config import ConfigError

    store = GridStore()  # chế độ S3
    monkeypatch.setattr(
        "co2.api.grid.get_filesystem", lambda: (_ for _ in ()).throw(ConfigError("thiếu X"))
    )
    with pytest.raises(GridError, match="Thiếu cấu hình"):
        store.exists("daily")


def test_dataset_is_opened_once(grid_data, monkeypatch):
    import xarray as xr

    calls = []
    real = xr.open_zarr
    monkeypatch.setattr(xr, "open_zarr", lambda *a, **k: calls.append(a) or real(*a, **k))
    store = GridStore(root=grid_data.root)
    try:
        for _ in range(3):
            store.info("daily")
            store.read_slice("daily", date(2026, 9, 1), ["n_obs"])
        assert len(calls) == 1
    finally:
        store.close()


def test_read_slice_equals_raw_zarr(grid_data, grid_store):
    """Đối chiếu trực tiếp với mảng đã ghi (tinh thần nghiệm thu U3.11: so một ô với Zarr)."""
    arrays = grid_store.read_slice("monthly", date(2026, 9, 1), ["xco2_mean", "n_obs"])
    assert arrays["xco2_mean"].shape == (20, 30)
    assert float(arrays["xco2_mean"][2, 3]) == pytest.approx(420.75)
    assert int(arrays["n_obs"][2, 3]) == 6
    assert np.isnan(arrays["xco2_mean"][5, 5]) and int(arrays["n_obs"][5, 5]) == 0


# ---------------------------------------------------------------- nhiều nguồn (GOSAT-2)
async def test_grid_store_reads_gosat2_separately(make_client, dead_engine, tmp_path):
    """Mỗi nguồn có Zarr riêng (`processed/grid/gosat2/...`); không `source` = OCO-2 (không có store)."""
    import pandas as pd
    import xarray as xr

    from co2.storage import paths

    n_lat, n_lon = 20, 18
    mean = np.full((1, n_lat, n_lon), np.nan, dtype="f4")
    n_obs = np.zeros((1, n_lat, n_lon), dtype="i4")
    mean[0, 0, 0], n_obs[0, 0, 0] = 415.25, 3
    ds = xr.Dataset(
        {
            "xco2_mean": (("time", "lat", "lon"), mean),
            "n_obs": (("time", "lat", "lon"), n_obs),
        },
        coords={
            "time": pd.date_range("2021-01-20", periods=1),
            "lat": 5.5 + np.arange(n_lat),
            "lon": 100.5 + np.arange(n_lon),
        },
        attrs={"source": "gosat2", "product_version": "v0220"},
    )
    path = tmp_path / paths.grid_xco2_zarr(1.0, source="gosat2")
    path.parent.mkdir(parents=True)
    ds.chunk({"time": 1}).to_zarr(path, mode="w-", consolidated=False)

    store = GridStore(root=tmp_path, res_deg=1.0)
    async with make_client(engine=dead_engine, grid_store=store) as c:
        t_oco = (await c.get(f"{URL}/times", params={"kind": "daily", "source": "oco2"})).json()
        t_gos = (await c.get(f"{URL}/times", params={"kind": "daily", "source": "gosat2"})).json()
        assert t_oco["times"] == []
        assert t_gos["times"] == ["2021-01-20"]
        sl = (await c.get(f"{URL}/daily/2021-01-20", params={"source": "gosat2"})).json()
        assert sl["source"] == "gosat2" and sl["cells"]["xco2_mean"] == [415.25]
        pt = (
            await c.get(f"{URL}/daily/point", params={"lat": 5.5, "lon": 100.5, "source": "gosat2"})
        ).json()
        assert pt["series"]["xco2_mean"] == [415.25]
        # mặc định OCO-2 (chưa có store) → 404; nguồn lạ → 422
        assert (await c.get(f"{URL}/daily/2021-01-20")).status_code == 404
        bad = await c.get(f"{URL}/times", params={"kind": "daily", "source": "x"})
        assert bad.status_code == 422


def test_grid_source_literal_matches_the_source_table():
    """`Source` (Literal tĩnh để OpenAPI liệt kê enum) phải luôn khớp bảng nguồn sounding."""
    import typing

    from co2 import domain

    assert typing.get_args(grid_mod.Source) == domain.SOUNDING_SOURCES


@pytest.mark.parametrize("source", ["acos", "oco3"])
async def test_grid_store_reads_new_sources_from_their_own_zarr(
    source, make_client, dead_engine, tmp_path
):
    """ACOS và OCO-3 cũng có Zarr riêng `processed/grid/<nguồn>/...` như GOSAT-2."""
    import pandas as pd
    import xarray as xr

    from co2.storage import paths

    ds = xr.Dataset(
        {
            "xco2_mean": (("time", "lat", "lon"), np.full((1, 4, 4), 412.5, dtype="f4")),
            "n_obs": (("time", "lat", "lon"), np.full((1, 4, 4), 2, dtype="i4")),
        },
        coords={
            "time": pd.date_range("2026-10-31", periods=1),
            "lat": 5.5 + np.arange(4),
            "lon": 100.5 + np.arange(4),
        },
        attrs={"source": source},
    )
    path = tmp_path / paths.grid_xco2_zarr(1.0, source=source)
    path.parent.mkdir(parents=True)
    ds.chunk({"time": 1}).to_zarr(path, mode="w-", consolidated=False)

    store = GridStore(root=tmp_path, res_deg=1.0)
    async with make_client(engine=dead_engine, grid_store=store) as c:
        t = (await c.get(f"{URL}/times", params={"kind": "daily", "source": source})).json()
        assert t["times"] == ["2026-10-31"]
        sl = (await c.get(f"{URL}/daily/2026-10-31", params={"source": source})).json()
        assert sl["source"] == source and sl["cells"]["xco2_mean"][0] == 412.5
        # nguồn khác trong cùng thư mục gốc vẫn không có dữ liệu
        other = "oco3" if source == "acos" else "acos"
        t2 = (await c.get(f"{URL}/times", params={"kind": "daily", "source": other})).json()
        assert t2["times"] == []
