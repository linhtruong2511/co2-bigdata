"""M4.6 Aux Regridder: ERA5 theo giờ (0,25°) -> lưới XCO2 theo ngày (cùng AOI, cùng độ phân giải).

Mỗi ngày UTC cho các biến (đơn vị gốc của ERA5):
  <v>_mean  trung bình 24 giờ của u10, v10, t2m (K), blh (m), sp (Pa)
  <v>_op    giá trị tại giờ vệ tinh bay qua (OVERPASS_HOUR_UTC): gió, nhiệt độ, lớp biên tại lúc đo
  tp_sum    tổng lượng mưa trong ngày (m; ERA5 cho lượng tích lũy mỗi giờ)
Nội suy tuyến tính đôi, tách theo hai trục; ô lưới đích nằm trong phạm vi lưới ERA5 nên không ngoại suy.
"""
from __future__ import annotations

import numpy as np
import xarray as xr

import gridding
from config import AuxParams, Params

INSTANT = ("u10", "v10", "t2m", "blh", "sp")
ACCUM = ("tp",)
OUT_VARS = tuple(f"{v}_mean" for v in INSTANT) + tuple(f"{v}_op" for v in INSTANT) + ("tp_sum",)
EXPECTED_HOURS = 24


def interp_matrix(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Ma trận (len(dst) x len(src)) của nội suy tuyến tính 1-D; src tăng dần."""
    src, dst = np.asarray(src, float), np.asarray(dst, float)
    if dst.min() < src[0] - 1e-9 or dst.max() > src[-1] + 1e-9:
        raise ValueError(f"lưới đích [{dst.min()}, {dst.max()}] vượt phạm vi nguồn [{src[0]}, {src[-1]}]")
    i = np.clip(np.searchsorted(src, dst, side="right") - 1, 0, len(src) - 2)
    w = (dst - src[i]) / (src[i + 1] - src[i])
    m = np.zeros((len(dst), len(src)))
    m[np.arange(len(dst)), i] = 1 - w
    m[np.arange(len(dst)), i + 1] = w
    return m


def regrid_day(ds: xr.Dataset, p: Params, aux: AuxParams | None = None) -> dict[str, np.ndarray]:
    """ds: ERA5 một ngày UTC (24 giờ). Trả về {tên biến: mảng float32 (lat, lon) trên lưới của p}."""
    aux = aux or AuxParams()
    tname = "valid_time" if "valid_time" in ds.coords else "time"
    missing = [v for v in INSTANT + ACCUM if v not in ds.data_vars]
    if missing:
        raise ValueError(f"thiếu biến ERA5: {missing}")
    ds = ds.sortby("latitude").sortby("longitude")
    hours = ds[tname].dt.hour.values
    if hours.size != EXPECTED_HOURS or sorted(hours) != list(range(EXPECTED_HOURS)):
        raise ValueError(f"cần đủ 24 giờ 0..23, có {hours.tolist()}")
    if aux.overpass_hour_utc not in hours:
        raise ValueError(f"không có giờ {aux.overpass_hour_utc}")
    h_op = int(np.flatnonzero(hours == aux.overpass_hour_utc)[0])

    lat, lon = gridding.coords(p)
    wlat = interp_matrix(ds["latitude"].values, lat)
    wlon = interp_matrix(ds["longitude"].values, lon)

    def regrid(a2d: np.ndarray) -> np.ndarray:
        if not np.isfinite(a2d).all():
            raise ValueError("ERA5 có giá trị không hữu hạn")
        return (wlat @ a2d.astype(np.float64) @ wlon.T).astype(np.float32)

    out = {}
    for v in INSTANT:
        a = ds[v].transpose(tname, "latitude", "longitude").values
        out[f"{v}_mean"] = regrid(a.mean(axis=0, dtype=np.float64))
        out[f"{v}_op"] = regrid(a[h_op])
    tp = ds["tp"].transpose(tname, "latitude", "longitude").values
    out["tp_sum"] = regrid(tp.sum(axis=0, dtype=np.float64))
    return out
