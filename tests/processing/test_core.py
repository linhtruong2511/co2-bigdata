"""Phần tính toán thuần của M4 (QC, cắt AOI, gộp lưới): port từ prototype + ca biên.

Không cần Postgres/S3/Dask; dữ liệu tổng hợp.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from co2 import domain
from co2.processing import gridding
from co2.processing.params import Params
from co2.processing.qc import apply_qc, qc_mask
from co2.processing.subset import aoi_mask

P = Params(aoi=(100.0, 5.0, 102.0, 7.0), res_deg=0.5)  # lưới 4 x 4


def frame(lat, lon, xco2, unc=None, qf=None):
    n = len(lat)
    return pd.DataFrame(
        {
            "lat": lat,
            "lon": lon,
            "xco2": xco2,
            "xco2_uncertainty": unc if unc is not None else [0.5] * n,
            "xco2_quality_flag": qf if qf is not None else [0] * n,
        }
    )


# --- Params ---------------------------------------------------------------------------


def test_params_defaults_come_from_domain():
    p = Params()
    assert p.aoi == domain.AOI and p.res_deg == domain.GRID_RES_DEG
    assert p.shape == (200, 180)


def test_params_hash_is_stable_and_matches_prototype():
    # Cùng công thức với prototype M4 → khớp băm trong processing_log.json cũ
    assert Params().hash() == "fd304b3a647e"
    assert Params().hash() == Params(aoi=list(domain.AOI)).hash()  # list hay tuple như nhau


def test_params_hash_changes_with_every_field():
    base = Params().hash()
    for change in (
        {"xco2_max": 500.0},
        {"xco2_min": 310.0},
        {"require_flag0": False},
        {"res_deg": 0.25},
        {"aoi": (100.0, 5.0, 117.0, 25.0)},
    ):
        assert Params(**change).hash() != base, change


@pytest.mark.parametrize(
    "kw",
    [
        {"xco2_min": 500.0, "xco2_max": 400.0},
        {"xco2_min": 400.0, "xco2_max": 400.0},
        {"res_deg": 0.0},
        {"res_deg": 0.3},  # AOI không chia hết
        {"aoi": (102.0, 5.0, 100.0, 7.0)},
    ],
)
def test_params_validates_on_creation(kw):
    with pytest.raises(ValueError):
        Params(**kw)


def test_params_is_frozen():
    with pytest.raises(AttributeError):
        Params().res_deg = 1.0  # type: ignore[misc]


# --- lưới ----------------------------------------------------------------------------


def test_shape_and_coords():
    assert P.shape == (4, 4)
    lat, lon = gridding.coords(P)
    assert lat[0] == pytest.approx(5.25) and lon[-1] == pytest.approx(101.75)
    assert np.all(np.diff(lat) > 0) and np.all(np.diff(lon) > 0)


# --- QC ------------------------------------------------------------------------------


def test_qc_filters():
    df = frame(
        [5.1] * 6,
        [100.1] * 6,
        [420, 420, np.nan, 200, 600, 420],
        unc=[0.5, 0.5, 0.5, 0.5, 0.5, 0],
        qf=[0, 1, 0, 0, 0, 0],
    )
    assert len(apply_qc(df, P)) == 1


def test_qc_range_is_inclusive_and_uncertainty_must_be_positive_finite():
    df = frame(
        [5.1] * 6,
        [100.1] * 6,
        [300.0, 550.0, 299.99, 550.01, 420.0, 420.0],
        unc=[0.5, 0.5, 0.5, 0.5, np.nan, -1.0],
    )
    assert qc_mask(df, P).tolist() == [True, True, False, False, False, False]


def test_qc_infinite_and_fill_values_are_dropped():
    df = frame([5.1] * 3, [100.1] * 3, [np.inf, -9.999e5, 420.0])
    assert qc_mask(df, P).tolist() == [False, False, True]


def test_qc_flag_can_be_relaxed():
    df = frame([5.1] * 3, [100.1] * 3, [420.0] * 3, qf=[0, 1, 2])
    assert qc_mask(df, P).sum() == 1
    relaxed = Params(aoi=P.aoi, res_deg=P.res_deg, require_flag0=False)
    assert qc_mask(df, relaxed).sum() == 3


def test_qc_float_flag_with_nan_is_dropped():
    df = frame([5.1] * 2, [100.1] * 2, [420.0] * 2, qf=[0.0, np.nan])
    assert qc_mask(df, P).tolist() == [True, False]


def test_qc_drops_nat_time():
    df = pd.DataFrame(
        {
            "time": pd.to_datetime(["2021-01-20T00:00:00Z", None], utc=True),
            "xco2": np.array([412.0, 412.0], dtype="f4"),
            "xco2_uncertainty": np.array([0.5, 0.5], dtype="f4"),
            "xco2_quality_flag": np.array([0, 0], dtype="i1"),
        }
    )
    out = apply_qc(df, Params())
    assert len(out) == 1 and out["time"].notna().all()


def test_qc_empty_and_missing_column():
    assert len(apply_qc(frame([], [], []), P)) == 0
    with pytest.raises(KeyError):
        qc_mask(frame([5.1], [100.1], [420.0]).drop(columns="xco2_uncertainty"), P)


def test_qc_resets_index_and_keeps_columns():
    df = frame([5.1, 5.2, 5.3], [100.1] * 3, [420.0, 200.0, 421.0])
    out = apply_qc(df, P)
    assert out.index.tolist() == [0, 1] and list(out.columns) == list(df.columns)


# --- discover (thuần: list_raw_files được thay bằng bản giả, không cần Postgres) ------------


def _row(id_, name, version):
    return SimpleNamespace(
        id=id_,
        file_name=name,
        object_key=f"raw/{name}",
        checksum="c",
        size_bytes=1,
        version=version,
    )


def test_discover_prefers_newer_version_for_same_day(monkeypatch):
    from datetime import date

    from co2.processing import discover as discover_mod

    seen = {}
    rows = [
        _row(1, "oco2_LtCO2_260101_B11300Ar_261104201122s.nc4", "v11.2r"),  # mốc xử lý mới hơn
        _row(2, "oco2_LtCO2_260101_B11300Ar_240918000000s.nc4", "v11.3r"),  # nhưng version cao hơn
        _row(3, "oco2_LtCO2_260102_B11300Ar_240918000000s.nc4", "v11.2r"),
    ]

    def fake_list(**kw):
        seen.update(kw)
        return rows

    monkeypatch.setattr(discover_mod, "list_raw_files", fake_list)
    tasks = discover_mod.discover(date(2026, 1, 1), date(2026, 1, 2))
    assert seen["version"] is None and seen["product"] == domain.OCO2_SHORT_NAME
    assert [(t.raw_file_id, t.day, t.version, t.source) for t in tasks] == [
        (2, date(2026, 1, 1), "v11.3r", "oco2"),
        (3, date(2026, 1, 2), "v11.2r", "oco2"),
    ]


def test_discover_gosat2_uses_default_product_and_name_parser(monkeypatch):
    from datetime import date

    from co2.processing import discover as discover_mod

    seen = {}

    def fake_list(**kw):
        seen.update(kw)
        return [_row(7, "GOSAT2TFTS220210120_02SWFPV0220000018.h5", "v0220")]

    monkeypatch.setattr(discover_mod, "list_raw_files", fake_list)
    (t,) = discover_mod.discover(date(2021, 1, 20), date(2021, 1, 20), source=domain.GOSAT2_SOURCE)
    assert seen["product"] == domain.GOSAT2_PRODUCT and seen["source"] == "gosat2"
    assert (t.source, t.version, t.day) == ("gosat2", "v0220", date(2021, 1, 20))


def test_rawtask_positional_signature_is_backward_compatible():
    from datetime import date

    from co2.processing.discover import RawTask

    t = RawTask(1, "f", "k", None, None, date(2026, 1, 1))
    assert t.source == domain.OCO2_SOURCE and t.version == domain.OCO2_VERSION


# --- AOI -----------------------------------------------------------------------------


def test_aoi_mask_includes_borders_and_rejects_nan():
    aoi = (100.0, 5.0, 118.0, 25.0)
    lat = np.array([5.0, 25.0, 4.999, 25.001, 10.0, np.nan, 10.0, 10.0])
    lon = np.array([100.0, 118.0, 105.0, 105.0, 99.999, 105.0, np.nan, 118.001])
    assert aoi_mask(lat, lon, aoi).tolist() == [
        True,
        True,
        False,
        False,
        False,
        False,
        False,
        False,
    ]


def test_aoi_mask_float32_inputs():
    lat = np.array([5.0, 24.99], dtype="f4")
    lon = np.array([100.0, 117.99], dtype="f4")
    assert aoi_mask(lat, lon, domain.AOI).all()


# --- gộp lưới ngày --------------------------------------------------------------------


def test_grid_values_and_edges():
    df = frame(
        [5.1, 5.2, 5.6, 7.0],
        [100.1, 100.2, 100.1, 102.0],
        [420, 422, 430, 410],
        unc=[1.0, 3.0, 2.0, 2.0],
    )
    g = gridding.grid_day(df, P)
    assert g["n_obs"].sum() == 4
    assert g["n_obs"][0, 0] == 2 and g["xco2_mean"][0, 0] == pytest.approx(421)
    assert g["xco2_std"][0, 0] == pytest.approx(1.0)  # std tổng thể của 420, 422
    assert g["xco2_unc_mean"][0, 0] == pytest.approx(2.0)
    assert g["n_obs"][1, 0] == 1  # lat 5.6 → hàng 1
    assert g["n_obs"][3, 3] == 1  # điểm đúng biên đông-bắc vào ô cuối
    assert np.isnan(g["xco2_mean"][2, 2]) and g["n_obs"][2, 2] == 0


def test_grid_dtypes_and_shapes():
    g = gridding.grid_day(frame([5.1], [100.1], [420.0]), P)
    assert set(g) == set(gridding.VARS)
    assert all(a.shape == (4, 4) for a in g.values())
    assert g["n_obs"].dtype == np.int32
    assert all(g[k].dtype == np.float32 for k in ("xco2_mean", "xco2_std", "xco2_unc_mean"))


def test_empty_day():
    g = gridding.grid_day(frame([], [], []), P)
    assert g["n_obs"].sum() == 0 and np.isnan(g["xco2_mean"]).all()
    assert np.isnan(g["xco2_std"]).all() and np.isnan(g["xco2_unc_mean"]).all()


def test_single_observation_has_zero_std():
    g = gridding.grid_day(frame([5.1], [100.1], [421.5], unc=[0.7]), P)
    assert g["n_obs"][0, 0] == 1 and g["xco2_std"][0, 0] == 0.0
    assert g["xco2_mean"][0, 0] == pytest.approx(421.5) and g["xco2_unc_mean"][
        0, 0
    ] == pytest.approx(0.7)


def test_cell_boundaries_belong_to_the_upper_cell():
    # 5.5 là biên giữa ô hàng 0 và hàng 1 → thuộc hàng 1; 100.5 → cột 1
    g = gridding.grid_day(frame([5.5, 5.4999], [100.5, 100.4999], [420.0, 420.0]), P)
    assert g["n_obs"][1, 1] == 1 and g["n_obs"][0, 0] == 1


def test_points_outside_aoi_or_nan_are_ignored_not_clamped_into_edge_cells():
    df = frame(
        [4.0, 8.0, np.nan, 5.1, 5.1, 5.1],
        [100.1, 100.1, 100.1, 99.0, 103.0, np.nan],
        [420.0] * 6,
    )
    g = gridding.grid_day(df, P)
    assert g["n_obs"].sum() == 0 and np.isnan(g["xco2_mean"]).all()

    df = frame([5.1, 4.0], [100.1, 100.1], [420.0, 999.0])
    g = gridding.grid_day(df, P)
    assert g["n_obs"].sum() == 1 and g["xco2_mean"][0, 0] == pytest.approx(420.0)


def test_grid_is_independent_of_row_order():
    rng = np.random.default_rng(1)
    n = 500
    df = frame(
        rng.uniform(5, 7, n),
        rng.uniform(100, 102, n),
        420 + rng.normal(size=n),
        unc=rng.uniform(0.3, 1.0, n),
    )
    a = gridding.grid_day(df, P)
    b = gridding.grid_day(df.sample(frac=1.0, random_state=3), P)
    np.testing.assert_array_equal(a["n_obs"], b["n_obs"])
    np.testing.assert_allclose(a["xco2_mean"], b["xco2_mean"], equal_nan=True, atol=1e-4)
    np.testing.assert_allclose(a["xco2_std"], b["xco2_std"], equal_nan=True, atol=1e-3)


def test_grid_matches_pandas_groupby_reference():
    rng = np.random.default_rng(2)
    n = 2000
    lat, lon = rng.uniform(5, 7, n), rng.uniform(100, 102, n)
    x = 420 + rng.normal(scale=2.0, size=n)
    g = gridding.grid_day(frame(lat, lon, x), P)
    iy = np.minimum((lat - 5) // 0.5, 3).astype(int)
    ix = np.minimum((lon - 100) // 0.5, 3).astype(int)
    ref = (
        pd.DataFrame({"iy": iy, "ix": ix, "x": x})
        .groupby(["iy", "ix"])["x"]
        .agg(["mean", "std", "count"])
    )
    for (i, j), r in ref.iterrows():
        assert g["n_obs"][i, j] == r["count"]
        assert g["xco2_mean"][i, j] == pytest.approx(r["mean"], abs=1e-3)
        assert g["xco2_std"][i, j] == pytest.approx(
            r["std"] * np.sqrt((r["count"] - 1) / r["count"]), abs=1e-3
        )


def test_numerical_stability_for_nearly_equal_values():
    # Trừ SHIFT trước khi bình phương: std của giá trị gần như bằng nhau không bị âm/NaN
    g = gridding.grid_day(frame([5.1] * 50, [100.1] * 50, [420.123456] * 50), P)
    assert g["xco2_std"][0, 0] == pytest.approx(0.0, abs=1e-3)


# --- tổng hợp nhiều ngày ----------------------------------------------------------------


def _stack(frames):
    return xr.concat(
        [
            xr.Dataset({k: (("lat", "lon"), v) for k, v in gridding.grid_day(d, P).items()})
            for d in frames
        ],
        dim="time",
    )


def test_aggregate_matches_pooled():
    rng = np.random.default_rng(0)
    a = frame([5.1] * 5, [100.1] * 5, 420 + rng.normal(size=5))
    b = frame([5.1] * 7, [100.1] * 7, 425 + rng.normal(size=7))
    agg = gridding.aggregate(_stack([a, b]))
    allx = np.concatenate([a["xco2"], b["xco2"]])
    assert float(agg["xco2_mean"][0, 0]) == pytest.approx(allx.mean(), abs=1e-3)
    assert float(agg["xco2_std"][0, 0]) == pytest.approx(allx.std(), abs=1e-3)
    assert int(agg["n_obs"][0, 0]) == 12 and int(agg["n_days"][0, 0]) == 2


def test_aggregate_with_empty_days_and_cells():
    a = frame([5.1], [100.1], [420.0])
    empty = frame([], [], [])
    agg = gridding.aggregate(_stack([a, empty, empty]))
    assert int(agg["n_days"][0, 0]) == 1 and float(agg["xco2_mean"][0, 0]) == pytest.approx(420.0)
    assert np.isnan(agg["xco2_mean"].values[1, 1]) and int(agg["n_obs"][1, 1]) == 0
    assert int(agg["n_days"][1, 1]) == 0


def test_aggregate_of_all_empty_is_all_nan():
    agg = gridding.aggregate(_stack([frame([], [], [])] * 2))
    assert agg["xco2_mean"].isnull().all() and int(agg["n_obs"].sum()) == 0
