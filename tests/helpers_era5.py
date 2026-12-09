"""Dữ liệu ERA5 giả cho test (giống định dạng thật của CDS: trục ``valid_time``, ``latitude`` giảm dần)."""

from __future__ import annotations

import zipfile
from datetime import date
from pathlib import Path

import numpy as np
import xarray as xr

from co2 import domain

INSTANT = ["u10", "v10", "t2m", "blh", "sp"]
BASE = {"u10": 1.0, "v10": -1.0, "t2m": 295.0, "blh": 500.0, "sp": 100500.0, "tp": 0.0001}


def make_era5_ds(
    days: list[date],
    *,
    vars_: list[str] | None = None,
    lat=None,
    lon=None,
    tname: str = "valid_time",
    hours=range(24),
    nan_var: str | None = None,
    field=None,
    expver: bool = False,
) -> xr.Dataset:
    """ERA5 giả cho ``days`` (24 giờ mỗi ngày). ``field(var, hour, lat2d, lon2d) -> ndarray`` đổi giá trị."""
    vars_ = vars_ or list(domain.ERA5_SHORT_VARS)
    times = np.array(
        [np.datetime64(d) + np.timedelta64(h, "h") for d in days for h in hours],
        dtype="datetime64[ns]",
    )
    lat = np.arange(25, 4.99, -0.25) if lat is None else np.asarray(lat)
    lon = np.arange(100, 118.01, 0.25) if lon is None else np.asarray(lon)
    lat2, lon2 = np.meshgrid(lat, lon, indexing="ij")
    data = {}
    for v in vars_:
        a = np.empty((len(times), len(lat), len(lon)), np.float32)
        for i, t in enumerate(times):
            hour = int((t - t.astype("datetime64[D]")) / np.timedelta64(1, "h"))
            a[i] = field(v, hour, lat2, lon2) if field else BASE[v] + 0.001 * hour
        if v == nan_var:
            a[:] = np.nan
        data[v] = ((tname, "latitude", "longitude"), a)
    ds = xr.Dataset(data, coords={tname: times, "latitude": lat, "longitude": lon})
    if expver:  # CDS trộn ERA5 (expver=1) và ERA5T (expver=5): mỗi thời điểm chỉ một bản có giá trị
        half = len(times) // 2
        both = ds.expand_dims(expver=[1, 5]).copy(deep=True)
        for v in vars_:
            both[v].loc[{"expver": 1}] = both[v].sel(expver=1).where(both[tname] < times[half])
            both[v].loc[{"expver": 5}] = both[v].sel(expver=5).where(both[tname] >= times[half])
        ds = both
    return ds


class FakeCdsClient:
    """Thay ``cdsapi.Client``: ``retrieve`` ghi NetCDF (hoặc zip instant+accum) cho các ngày được hỏi.

    ``fail``: danh sách ngoại lệ ném lần lượt ở các lần gọi đầu; ``skip_days``: ngày CDS "không trả".
    """

    def __init__(self, mode="nc", fail=None, skip_days=(), **ds_kw):
        self.mode, self.fail, self.skip_days, self.ds_kw = (
            mode,
            list(fail or []),
            set(skip_days),
            ds_kw,
        )
        self.calls: list[tuple[str, dict]] = []

    def retrieve(self, dataset, request, target):
        self.calls.append((dataset, request))
        if self.fail:
            raise self.fail.pop(0)
        y, m = int(request["year"][0]), int(request["month"][0])
        days = [date(y, m, int(d)) for d in request["day"]]
        days = [d for d in days if d not in self.skip_days]
        target = Path(target)
        if self.mode == "zip":  # CDS mới: tách luồng instant và accum
            a, b = target.with_name("a.nc"), target.with_name("b.nc")
            make_era5_ds(days, vars_=INSTANT, **self.ds_kw).to_netcdf(a, engine="h5netcdf")
            make_era5_ds(days, vars_=["tp"], **self.ds_kw).to_netcdf(b, engine="h5netcdf")
            with zipfile.ZipFile(target, "w") as z:
                z.write(a, "data_stream-oper_stepType-instant.nc")
                z.write(b, "data_stream-oper_stepType-accum.nc")
            a.unlink()
            b.unlink()
        else:
            make_era5_ds(days, expver=self.mode == "expver", **self.ds_kw).to_netcdf(
                target, engine="h5netcdf"
            )


def write_day_file(path: Path, day: date, **kw) -> Path:
    """Một tệp ERA5 ngày hợp lệ (đủ 6 biến × 24 giờ)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    make_era5_ds([day], **kw).to_netcdf(path, engine="h5netcdf")
    return path
