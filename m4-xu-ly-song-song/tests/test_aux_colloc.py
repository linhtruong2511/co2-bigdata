"""Kiem thu M4.6 (Aux Regridder) va M4.7 (Collocator) bang du lieu tong hop."""
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest
import xarray as xr

import aux_regrid
import collocation
import config
import gridding
import pipeline
import writer

P = config.Params(aoi=(100.0, 5.0, 102.0, 7.0), res_deg=0.5)   # luoi 4 x 4
CP = config.CollocParams(radius_km=50.0, window_hours=1)


# ---------------- M4.6 ----------------
def era5_day(day=date(2026, 1, 1), a=2.0, b=3.0, drop_hour=None, nan=False):
    """ERA5 gia: truong tuyen tinh theo lat/lon (noi suy tuyen tinh doi phai chinh xac)."""
    lat = np.arange(8.0, 4.99, -0.25)          # giam dan nhu CDS, phu AOI 5..7
    lon = np.arange(99.0, 103.01, 0.25)
    hours = [h for h in range(24) if h != drop_hour]
    t = np.array([np.datetime64(day) + np.timedelta64(h, "h") for h in hours], dtype="datetime64[ns]")
    LA, LO = np.meshgrid(lat, lon, indexing="ij")
    base = a * LA + b * LO
    data = {}
    for k, v in enumerate(aux_regrid.INSTANT):
        arr = np.stack([base + 100 * k + h for h in hours]).astype(np.float32)   # them h: trung binh = +11.5
        data[v] = (("valid_time", "latitude", "longitude"), arr)
    data["tp"] = (("valid_time", "latitude", "longitude"),
                  np.stack([np.full_like(base, 0.001) for _ in hours]).astype(np.float32))
    if nan:
        data["u10"][1][0, 0, 0] = np.nan
    return xr.Dataset(data, coords={"valid_time": t, "latitude": lat, "longitude": lon})


def test_interp_matrix_exact_for_linear_and_bounds():
    src = np.arange(0, 5.01, 0.25)
    m = interp_ok = aux_regrid.interp_matrix(src, np.array([0.0, 0.1, 2.33, 5.0]))
    assert np.allclose(m @ (3 * src + 1), 3 * np.array([0.0, 0.1, 2.33, 5.0]) + 1)
    assert np.allclose(m.sum(axis=1), 1)
    with pytest.raises(ValueError):
        aux_regrid.interp_matrix(src, np.array([5.1]))


def test_regrid_day_values():
    out = aux_regrid.regrid_day(era5_day(), P, config.AuxParams(overpass_hour_utc=6))
    lat, lon = gridding.coords(P)
    truth = 2.0 * lat[:, None] + 3.0 * lon[None, :]
    assert set(out) == set(aux_regrid.OUT_VARS)
    assert all(v.shape == P.shape and v.dtype == np.float32 for v in out.values())
    assert np.allclose(out["u10_mean"], truth + 11.5, atol=1e-3)            # u10: k=0, mean(h)=11.5
    assert np.allclose(out["u10_op"], truth + 6, atol=1e-3)                 # gio 06
    assert np.allclose(out["v10_mean"], truth + 100 + 11.5, atol=1e-3)
    assert np.allclose(out["tp_sum"], 0.024, atol=1e-6)                     # 24 x 0.001


def test_regrid_day_rejects_bad_input():
    with pytest.raises(ValueError, match="24 giờ"):
        aux_regrid.regrid_day(era5_day(drop_hour=5), P)
    with pytest.raises(ValueError, match="không hữu hạn"):
        aux_regrid.regrid_day(era5_day(nan=True), P)
    with pytest.raises(ValueError, match="thiếu biến"):
        aux_regrid.regrid_day(era5_day().drop_vars("blh"), P)
    big = config.Params(aoi=(90.0, 5.0, 102.0, 7.0), res_deg=0.5)           # vuot pham vi ERA5
    with pytest.raises(ValueError, match="vượt phạm vi"):
        aux_regrid.regrid_day(era5_day(), big)


# ---------------- M4.7 ----------------
def test_haversine_known_values():
    assert collocation.haversine_km(0, 0, 1, 0) == pytest.approx(111.195, abs=0.01)
    assert collocation.haversine_km(10, 100, 10, 100) == 0


def meas(rows):
    return pd.DataFrame(rows, columns=["station_id", "time", "parameter", "value"]).assign(
        time=lambda d: pd.to_datetime(d["time"], utc=True))


def test_station_window_features_mean_skips_gaps():
    m = meas([("A", "2026-01-01 05:00", "no2", 10.0), ("A", "2026-01-01 07:00", "no2", 20.0),
              ("A", "2026-01-01 07:00", "co", 1.0), ("A", "2026-01-01 12:00", "no2", 99.0)])
    f = collocation.station_window_features(m, window_hours=1, params=("no2", "co"))
    h6 = int(pd.Timestamp("2026-01-01 06:00", tz="UTC").timestamp() // 3600)
    row = f.loc[("A", h6)]
    assert row["st_no2"] == pytest.approx(15.0)       # trung binh 05h va 07h, gio 06 thieu
    assert row["st_co"] == 1.0 and row["st_n_hours"] == 2
    h9 = h6 + 3
    assert np.isnan(f.loc[("A", h9)]["st_no2"]) and f.loc[("A", h9)]["st_n_hours"] == 0


def make_aux(day=date(2026, 1, 1)):
    shape = (1,) + P.shape
    lat, lon = gridding.coords(P)
    data = {v: (("time", "lat", "lon"), np.full(shape, i + 1.0, np.float32))
            for i, v in enumerate(aux_regrid.OUT_VARS)}
    data["t2m_mean"][1][0, 1, 2] = 300.0              # o (iy=1, ix=2) khac biet
    return xr.Dataset(data, coords={"time": pd.to_datetime([day]), "lat": lat, "lon": lon})


def test_collocate_matching_rules():
    # luoi 0.5 deg tu (100,5): sounding 0 o (5.75,101.25) -> (iy=1, ix=2)
    snd = pd.DataFrame({
        "sounding_id": [1, 2, 3, 4], "source": "oco2", "version": "x",
        "time": pd.to_datetime(["2026-01-01 06:10", "2026-01-01 06:10", "2026-01-01 06:10",
                                "2026-01-02 06:10"], utc=True),
        "lat": [5.75, 5.75, 6.5, 5.75], "lon": [101.25, 101.30, 101.9, 101.25],
        "xco2": [420.0] * 4, "xco2_uncertainty": [0.5] * 4, "xco2_quality_flag": [0] * 4})
    stations = pd.DataFrame({"station_id": ["A", "B", "C"], "latitude": [5.75, 6.5, np.nan],
                             "longitude": [101.30, 101.95, 101.0]})
    m = meas([("A", "2026-01-01 05:00", "no2", 10.0), ("A", "2026-01-01 06:00", "no2", 20.0),
              ("A", "2026-01-01 07:00", "no2", 30.0), ("B", "2026-01-01 06:00", "no2", 7.0)])
    feats = collocation.station_window_features(m, CP.window_hours, params=("no2",))
    out = collocation.collocate(snd, stations, feats, make_aux(), P, CP, params=("no2",))

    assert len(out) == 4                                          # giu moi sounding
    assert list(out["cell_iy"][:1]) + list(out["cell_ix"][:1]) == [1, 2]
    idx_t2m = aux_regrid.OUT_VARS.index("t2m_mean") + 1.0                           # gia tri nen cua o thuong
    assert out.loc[0, "t2m_mean"] == 300.0 and out.loc[1, "t2m_mean"] == 300.0    # cung o (1, 2)
    assert out.loc[2, "t2m_mean"] == idx_t2m                                       # o (3, 3) la o thuong
    assert np.isnan(out.loc[3, "t2m_mean"])                       # ngay 02 khong co lop phu tro
    # sounding 0: tram A cach ~5 km, cua so 05-07h -> trung binh 20, 3 gio
    assert out.loc[0, "station_id"] == "A" and out.loc[0, "station_dist_km"] == pytest.approx(5.5, abs=0.3)
    assert out.loc[0, "st_no2"] == pytest.approx(20.0) and out.loc[0, "st_n_hours"] == 3 and out.loc[0, "has_station"]
    # sounding 2 gan tram B (khong gan A trong 50 km): chi co gio 06 -> 7.0
    assert out.loc[2, "station_id"] == "B" and out.loc[2, "st_no2"] == pytest.approx(7.0)
    # ngay 02: tram A gan nhung khong co du lieu trong cua so -> co tram, khong co du lieu
    assert out.loc[3, "station_id"] == "A" and not out.loc[3, "has_station"] and out.loc[3, "st_n_hours"] == 0
    assert out["nearest_station_km"].notna().all()


def test_collocate_outside_radius_is_blank():
    snd = pd.DataFrame({"sounding_id": [1], "source": "oco2", "version": "x",
                        "time": pd.to_datetime(["2026-01-01 06:10"], utc=True), "lat": [5.1], "lon": [100.1],
                        "xco2": [420.0], "xco2_uncertainty": [0.5], "xco2_quality_flag": [0]})
    stations = pd.DataFrame({"station_id": ["A"], "latitude": [6.9], "longitude": [101.9]})
    m = meas([("A", "2026-01-01 06:00", "no2", 10.0)])
    feats = collocation.station_window_features(m, 1, params=("no2",))
    out = collocation.collocate(snd, stations, feats, None, P, CP, params=("no2",))
    assert out.loc[0, "station_id"] is None and np.isnan(out.loc[0, "st_no2"]) and not out.loc[0, "has_station"]
    assert out.loc[0, "nearest_station_km"] > 50 and np.isnan(out.loc[0, "t2m_mean"])


# ---------------- tich hop: run_aux + run_collocate tren thu muc tam ----------------
@pytest.fixture
def world(tmp_path):
    ver = config.ERA5_VERSION
    raw = tmp_path / "raw"
    d = raw / config.ERA5_SOURCE / ver / "2026" / "01" / "01"
    d.mkdir(parents=True)
    name = "era5_sl_20260101.nc"
    era5_day().to_netcdf(d / name, engine="h5netcdf")
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps({f"{config.ERA5_SOURCE}/{ver}/{name}": {"status": "REGISTERED"}}))

    out = tmp_path / "out"
    snd = pd.DataFrame({"time": pd.to_datetime(["2026-01-01 06:10", "2026-01-01 06:20"], utc=True),
                        "lat": [5.75, 6.9], "lon": [101.25, 101.9], "xco2": [420.0, 421.0],
                        "xco2_uncertainty": [0.5, 0.5], "xco2_quality_flag": [0, 0],
                        "sounding_id": [1, 2]})
    writer.write_soundings(snd, out, "oco2", "x", date(2026, 1, 1), P)

    obs = tmp_path / "obs"
    (obs / "measurements" / "A").mkdir(parents=True)
    pd.DataFrame({"station_id": "A", "time": pd.to_datetime(["2026-01-01 05:00", "2026-01-01 06:00",
                                                            "2026-01-01 07:00"], utc=True),
                  "parameter": "no2", "value": [10.0, 20.0, 30.0], "unit": "ug/m3",
                  "qc_flag": np.int8(0)}).to_parquet(obs / "measurements" / "A" / "2026-01.parquet")
    pd.DataFrame({"station_id": ["A"], "latitude": [5.75], "longitude": [101.3]}).to_parquet(obs / "stations.parquet")
    return dict(raw=raw, manifest=mpath, out=out, obs=obs)


def test_run_aux_then_collocate_idempotent(world):
    r = pipeline.run_aux(date(2026, 1, 1), date(2026, 1, 1), P, None, world["out"], None,
                         manifest_path=world["manifest"], raw_dir=world["raw"], verbose=False)
    assert r["ok"] == 1 and r["errors"] == 0
    r2 = pipeline.run_aux(date(2026, 1, 1), date(2026, 1, 1), P, None, world["out"], None,
                          manifest_path=world["manifest"], raw_dir=world["raw"], verbose=False)
    assert r2["skipped"] == 1 and r2["ok"] == 0

    s1 = pipeline.run_collocate("oco2", date(2026, 1, 1), date(2026, 1, 2), P, CP, world["out"],
                                world["obs"], verbose=False)
    path = pipeline.colloc_path(world["out"], "oco2", date(2026, 1, 1))
    t1 = pd.read_parquet(path)
    assert s1["soundings"] == 2 and s1["with_aux"] == 2 and s1["has_station"] == 1
    assert t1.loc[t1["sounding_id"] == 1, "st_no2"].iloc[0] == pytest.approx(20.0)
    assert pd.isna(t1.loc[t1["sounding_id"] == 2, "station_id"].iloc[0])

    pipeline.run_collocate("oco2", date(2026, 1, 1), date(2026, 1, 2), P, CP, world["out"],
                           world["obs"], verbose=False)                       # chay lai: ghi de
    t2 = pd.read_parquet(path)
    pd.testing.assert_frame_equal(t1, t2)
    assert len(list(path.parent.glob("*.parquet"))) == 1
