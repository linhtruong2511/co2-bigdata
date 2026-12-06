"""Kiem thu connector + validator ERA5 voi cdsapi.Client gia lap (khong can mang)."""
import zipfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
import xarray as xr

import config as cfg
from connectors import cds_era5
from connectors.cds_era5 import CdsEra5Connector
from validators import validate_era5

SRC = cfg.SOURCES["era5"]
INSTANT = ["u10", "v10", "t2m", "blh", "sp"]


def make_ds(days, vars_=None, lat=None, lon=None, tname="valid_time", expver=False, nan_var=None):
    vars_ = vars_ or SRC["short_vars"]
    times = np.array([np.datetime64(d) + np.timedelta64(h, "h") for d in days for h in range(24)],
                     dtype="datetime64[ns]")
    lat = np.arange(25, 4.99, -0.25) if lat is None else lat
    lon = np.arange(100, 118.01, 0.25) if lon is None else lon
    shape = (len(times), len(lat), len(lon))
    base = {"u10": 1.0, "v10": -1.0, "t2m": 295.0, "blh": 500.0, "sp": 100500.0, "tp": 0.0001}
    data = {}
    for v in vars_:
        a = np.full(shape, base[v], np.float32) + np.random.default_rng(0).random(shape).astype(np.float32)
        if v == nan_var:
            a[:] = np.nan
        data[v] = ((tname, "latitude", "longitude"), a)
    ds = xr.Dataset(data, coords={tname: times, "latitude": lat, "longitude": lon})
    if expver:
        ds = ds.expand_dims(expver=[1, 5])
        ds = xr.concat([ds.sel(expver=[1]).where(ds[tname] < np.datetime64(days[-1])),
                        ds.sel(expver=[5]).where(ds[tname] >= np.datetime64(days[-1]))], "expver")
    return ds


class FakeClient:
    def __init__(self, mode="nc", fail=None):
        self.mode, self.fail, self.calls = mode, list(fail or []), []

    def retrieve(self, dataset, request, target):
        self.calls.append((dataset, request))
        if self.fail:
            raise self.fail.pop(0)
        days = [date(int(request["year"][0]), int(request["month"][0]), int(d)) for d in request["day"]]
        target = Path(target)
        if self.mode == "nc":
            make_ds(days).to_netcdf(target, engine="h5netcdf")
        elif self.mode == "expver":
            make_ds(days, expver=True).to_netcdf(target, engine="h5netcdf")
        else:  # zip gom instant + accum nhu CDS moi
            a, b = target.with_name("a.nc"), target.with_name("b.nc")
            make_ds(days, INSTANT).to_netcdf(a, engine="h5netcdf")
            make_ds(days, ["tp"]).to_netcdf(b, engine="h5netcdf")
            with zipfile.ZipFile(target, "w") as z:
                z.write(a, "data_stream-oper_stepType-instant.nc")
                z.write(b, "data_stream-oper_stepType-accum.nc")
            a.unlink(); b.unlink()


def connector(client):
    c = CdsEra5Connector("era5", SRC)
    c._client = lambda: client
    c.sleep = lambda s: None
    return c


def files_for(c, start, end):
    return c.search(start, end)


@pytest.mark.parametrize("mode", ["nc", "zip", "expver"])
def test_split_month_into_valid_daily_files(tmp_path, mode):
    client = FakeClient(mode)
    c = connector(client)
    fs = files_for(c, date(2025, 1, 30), date(2025, 1, 31))
    paths = c.download(fs, tmp_path)
    assert [p.name for p in paths] == ["era5_sl_20250130.nc", "era5_sl_20250131.nc"]
    assert paths[0].parent == tmp_path / "era5" / "single-levels" / "2025" / "01" / "30"
    assert len(client.calls) == 1                         # mot request cho ca thang
    assert client.calls[0][1]["day"] == ["30", "31"] and client.calls[0][1]["area"] == [25.0, 100.0, 5.0, 118.0]
    for p in paths:
        r = validate_era5(p, SRC)
        assert r["status"] == "REGISTERED", r["reject_reason"]
        assert r["n_times"] == 24 and r["n_lat"] == 81 and r["n_lon"] == 73
    assert not list((tmp_path / "_tmp").glob("*")), "tep tam phai duoc don"


def test_two_months_two_requests_and_rerun_skips(tmp_path):
    client = FakeClient()
    c = connector(client)
    fs = files_for(c, date(2025, 1, 31), date(2025, 2, 1))
    c.download(fs, tmp_path)
    assert len(client.calls) == 2
    c.download(fs, tmp_path)                              # da co -> khong goi CDS nua
    assert len(client.calls) == 2
    (tmp_path / "era5/single-levels/2025/02/01/era5_sl_20250201.nc").unlink()
    c.download(fs, tmp_path)                              # chi yeu cau ngay thieu
    assert len(client.calls) == 3 and client.calls[2][1]["day"] == ["01"]


def test_auth_error_stops_immediately(tmp_path):
    client = FakeClient(fail=[Exception("403 Client Error: Forbidden - required licences not accepted")])
    c = connector(client)
    with pytest.raises(SystemExit):
        c.download(files_for(c, date(2025, 1, 1), date(2025, 1, 1)), tmp_path)
    assert len(client.calls) == 1                         # khong thu lai


def test_transient_error_is_retried(tmp_path):
    client = FakeClient(fail=[ConnectionError("reset"), ConnectionError("reset")])
    c = connector(client)
    paths = c.download(files_for(c, date(2025, 1, 1), date(2025, 1, 1)), tmp_path)
    assert len(client.calls) == 3 and len(paths) == 1


def test_persistent_error_skips_month_without_crash(tmp_path):
    client = FakeClient(fail=[ConnectionError("x")] * 3)
    c = connector(client)
    assert c.download(files_for(c, date(2025, 1, 1), date(2025, 1, 1)), tmp_path) == []


def test_search_caps_at_latency():
    c = CdsEra5Connector("era5", SRC)
    fs = c.search(date.today() - timedelta(days=10), date.today())
    assert fs[-1].day == date.today() - timedelta(days=cfg.ERA5_LATENCY_DAYS)


# ---------------- validator ----------------
def write_day(tmp_path, ds, name="era5_sl_20250101.nc"):
    p = tmp_path / name
    ds.to_netcdf(p, engine="h5netcdf")
    return p


D = date(2025, 1, 1)


def test_validator_ok_and_range_warning(tmp_path):
    ds = make_ds([D])
    ds["t2m"] = ds["t2m"] + 100                            # 395 K -> canh bao
    r = validate_era5(write_day(tmp_path, ds), SRC)
    assert r["status"] == "REGISTERED" and any("t2m" in w for w in r["warnings"])


def test_validator_rejects_bad_files(tmp_path):
    assert validate_era5(write_day(tmp_path, make_ds([D], SRC["short_vars"][:-1])), SRC)["reject_reason"].startswith("thieu bien")
    assert "24 moc" in validate_era5(write_day(tmp_path, make_ds([D]).isel(valid_time=slice(0, 20))), SRC)["reject_reason"]
    assert "24 moc" in validate_era5(write_day(tmp_path, make_ds([D + timedelta(days=1)])), SRC)["reject_reason"]
    assert "AOI" in validate_era5(write_day(tmp_path, make_ds([D], lat=np.arange(20, 9.99, -0.25))), SRC)["reject_reason"]
    assert "toan NaN" in validate_era5(write_day(tmp_path, make_ds([D], nan_var="blh")), SRC)["reject_reason"]
    bad = tmp_path / "era5_sl_20250101.nc"
    bad.write_bytes(b"not a netcdf")
    assert "khong mo duoc" in validate_era5(bad, SRC)["reject_reason"]
