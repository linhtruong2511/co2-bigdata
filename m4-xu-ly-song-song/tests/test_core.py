"""Kiểm thử lõi M4 bằng dữ liệu tổng hợp (không cần dữ liệu NASA, không cần Dask)."""
import json
from datetime import date

import h5py
import numpy as np
import pandas as pd
import pytest
import xarray as xr

import config
import gridding
import pipeline
import writer
from qc import apply_qc

P = config.Params(aoi=(100.0, 5.0, 102.0, 7.0), res_deg=0.5)  # lưới 4 x 4


def frame(lat, lon, xco2, unc=None, qf=None):
    n = len(lat)
    return pd.DataFrame({
        "lat": lat, "lon": lon, "xco2": xco2,
        "xco2_uncertainty": unc if unc is not None else [0.5] * n,
        "xco2_quality_flag": qf if qf is not None else [0] * n,
    })


def test_shape_and_coords():
    assert P.shape == (4, 4)
    lat, lon = gridding.coords(P)
    assert lat[0] == pytest.approx(5.25) and lon[-1] == pytest.approx(101.75)


def test_qc_filters():
    df = frame([5.1] * 6, [100.1] * 6,
               [420, 420, np.nan, 200, 600, 420], unc=[0.5, 0.5, 0.5, 0.5, 0.5, 0],
               qf=[0, 1, 0, 0, 0, 0])
    assert len(apply_qc(df, P)) == 1


def test_grid_values_and_edges():
    df = frame([5.1, 5.2, 5.6, 7.0], [100.1, 100.2, 100.1, 102.0], [420, 422, 430, 410],
               unc=[1.0, 3.0, 2.0, 2.0])
    g = gridding.grid_day(df, P)
    assert g["n_obs"].sum() == 4
    assert g["n_obs"][0, 0] == 2 and g["xco2_mean"][0, 0] == pytest.approx(421)
    assert g["xco2_std"][0, 0] == pytest.approx(1.0)       # std tổng thể của 420, 422
    assert g["xco2_unc_mean"][0, 0] == pytest.approx(2.0)
    assert g["n_obs"][1, 0] == 1                            # lat 5.6 -> hàng 1
    assert g["n_obs"][3, 3] == 1                            # điểm đúng biên đông-bắc vào ô cuối
    assert np.isnan(g["xco2_mean"][2, 2]) and g["n_obs"][2, 2] == 0


def test_empty_day():
    g = gridding.grid_day(frame([], [], []), P)
    assert g["n_obs"].sum() == 0 and np.isnan(g["xco2_mean"]).all()


def test_aggregate_matches_pooled():
    rng = np.random.default_rng(0)
    a = frame([5.1] * 5, [100.1] * 5, 420 + rng.normal(size=5))
    b = frame([5.1] * 7, [100.1] * 7, 425 + rng.normal(size=7))
    ds = xr.concat([xr.Dataset({k: (("lat", "lon"), v) for k, v in gridding.grid_day(d, P).items()})
                    for d in (a, b)], dim="time")
    agg = gridding.aggregate(ds)
    allx = np.concatenate([a["xco2"], b["xco2"]])
    assert float(agg["xco2_mean"][0, 0]) == pytest.approx(allx.mean(), abs=1e-3)
    assert float(agg["xco2_std"][0, 0]) == pytest.approx(allx.std(), abs=1e-3)
    assert int(agg["n_obs"][0, 0]) == 12 and int(agg["n_days"][0, 0]) == 2


# ---------- tích hợp: tệp Lite tổng hợp + manifest giả ----------
def make_lite(path, n=200, seed=0, with_xco2=True):
    rng = np.random.default_rng(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(path, "w") as f:
        f["latitude"] = rng.uniform(4, 8, n).astype("f4")
        f["longitude"] = rng.uniform(99, 103, n).astype("f4")
        f["time"] = np.full(n, 1.7828e9)
        if with_xco2:
            f["xco2"] = rng.normal(420, 2, n).astype("f4")
        f["xco2_uncertainty"] = np.full(n, 0.6, "f4")
        f["xco2_quality_flag"] = rng.integers(0, 2, n).astype("i1")
        f["sounding_id"] = np.arange(n, dtype="u8")


@pytest.fixture
def env(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    manifest = {}
    ver = config.load_m1_config().SOURCES["oco2"]["version"]
    for i, day in enumerate([date(2026, 7, 1), date(2026, 7, 2), date(2026, 7, 3)]):
        name = f"oco2_{day:%y%m%d}.nc4"
        make_lite(raw / "oco2" / ver / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}" / name, seed=i,
                  with_xco2=(i != 2))  # tệp thứ 3 thiếu biến -> lỗi
        manifest[f"oco2/{ver}/{name}"] = {"status": "REGISTERED", "n_aoi_good": None}
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest))
    return {"raw": raw, "manifest": mpath, "out": tmp_path / "out"}


def run(env, **kw):
    return pipeline.run("oco2", date(2026, 7, 1), date(2026, 7, 3), P, env["out"], None,
                        manifest_path=env["manifest"], raw_dir=env["raw"], verbose=False, **kw)


def snapshot(out):
    ds = xr.open_zarr(writer.grid_store(out, P), consolidated=False).sel(time=slice("2026-07-01", "2026-07-03")).compute()
    files = sorted(str(p.relative_to(out)) for p in (out / "processed" / "soundings").rglob("*.parquet"))
    return ds, files


def test_error_isolation_and_idempotence(env):
    s1 = run(env)
    assert s1["ok"] == 2 and s1["errors"] == 1               # tệp hỏng không chặn tệp khác
    ds1, files1 = snapshot(env["out"])
    assert len(files1) == 2

    s2 = run(env)                                           # cùng tham số -> bỏ qua tệp OK
    assert s2["skipped"] == 2 and s2["ok"] == 0

    s3 = run(env, force=True)                               # ép chạy lại -> kết quả y hệt
    ds3, files3 = snapshot(env["out"])
    assert files3 == files1
    xr.testing.assert_identical(ds1.drop_attrs(), ds3.drop_attrs())
    assert int(ds3["n_obs"].sum()) == int(ds1["n_obs"].sum()) > 0


def test_param_change_reprocesses(env):
    run(env)
    p2 = config.Params(aoi=P.aoi, res_deg=0.5, xco2_max=500.0)
    s = pipeline.run("oco2", date(2026, 7, 1), date(2026, 7, 3), p2, env["out"], None,
                     manifest_path=env["manifest"], raw_dir=env["raw"], verbose=False)
    assert s["skipped"] == 0 and s["ok"] == 2
