"""M4.5 Gridder: gộp sounding vào ô lưới đều theo ngày; tổng hợp nhiều ngày. Hàm thuần.

Quy ước lưới: ``lat`` tăng dần (nam → bắc), ``lon`` tăng dần; tọa độ là **tâm ô**; ô
``[i, j]`` phủ ``[south + i·res, south + (i+1)·res) × [west + j·res, west + (j+1)·res)``, riêng
biên đông/bắc của AOI thuộc ô cuối.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import xarray as xr

from co2.processing.params import Params
from co2.processing.subset import aoi_mask

SHIFT = 400.0  # trừ trước khi bình phương để giảm sai số làm tròn khi tính độ lệch chuẩn
VARS = ("xco2_mean", "xco2_std", "n_obs", "xco2_unc_mean")


def coords(p: Params) -> tuple[np.ndarray, np.ndarray]:
    """Tọa độ tâm ô ``(lat, lon)``."""
    w, s, _, _ = p.aoi
    nlat, nlon = p.shape
    return (
        s + p.res_deg * (np.arange(nlat) + 0.5),
        w + p.res_deg * (np.arange(nlon) + 0.5),
    )


def cell_index(lat: np.ndarray, lon: np.ndarray, p: Params) -> tuple[np.ndarray, np.ndarray]:
    """Chỉ số ô ``(hàng lat, cột lon)``. Chỉ đúng cho điểm **trong AOI** (đã lọc): điểm đúng biên
    đông/bắc vào ô cuối. Gọi với điểm ngoài AOI/NaN thì kết quả không có nghĩa (``grid_day`` tự lọc)."""
    w, s, _, _ = p.aoi
    nlat, nlon = p.shape
    iy = np.clip(np.floor((lat - s) / p.res_deg).astype(np.int64), 0, nlat - 1)
    ix = np.clip(np.floor((lon - w) / p.res_deg).astype(np.int64), 0, nlon - 1)
    return iy, ix


def empty_grid(p: Params) -> dict[str, np.ndarray]:
    nlat, nlon = p.shape
    return {
        "xco2_mean": np.full((nlat, nlon), np.nan, np.float32),
        "xco2_std": np.full((nlat, nlon), np.nan, np.float32),
        "n_obs": np.zeros((nlat, nlon), np.int32),
        "xco2_unc_mean": np.full((nlat, nlon), np.nan, np.float32),
    }


def grid_day(df: pd.DataFrame, p: Params) -> dict[str, np.ndarray]:
    """Gộp các sounding (đã QC) của một ngày lên lưới. Cột cần: ``lat, lon, xco2,
    xco2_uncertainty``.

    ``std`` là độ lệch chuẩn tổng thể (ddof=0). Ô không có quan trắc: ``NaN`` và ``n_obs = 0``.
    Dòng có tọa độ NaN hoặc **ngoài AOI** bị bỏ qua (không bị dồn vào ô biên).

    Chỉ số ô tính bằng **độ chính xác của cột ``lat``/``lon`` đầu vào** (reader trả float32 như
    trong tệp Lite), giống prototype: điểm nằm sát biên ô (sai lệch cỡ 1e-6°, vd float32(18.4) =
    18.39999962) có thể rơi vào ô bên cạnh nếu tính bằng float64. Giữ như vậy để khớp số liệu cũ.
    """
    out = empty_grid(p)
    if len(df) == 0:
        return out
    lat = df["lat"].to_numpy()
    lon = df["lon"].to_numpy()
    keep = aoi_mask(lat, lon, p.aoi)
    if not keep.all():
        df, lat, lon = df[keep], lat[keep], lon[keep]
        if len(df) == 0:
            return out
    nlat, nlon = p.shape
    iy, ix = cell_index(lat, lon, p)
    flat = iy * nlon + ix
    size = nlat * nlon
    x = df["xco2"].to_numpy(np.float64) - SHIFT
    u = df["xco2_uncertainty"].to_numpy(np.float64)

    n = np.bincount(flat, minlength=size)
    sx = np.bincount(flat, weights=x, minlength=size)
    sxx = np.bincount(flat, weights=x * x, minlength=size)
    su = np.bincount(flat, weights=u, minlength=size)

    has = n > 0
    mean = np.full(size, np.nan)
    std = np.full(size, np.nan)
    umean = np.full(size, np.nan)
    mean[has] = sx[has] / n[has]
    std[has] = np.sqrt(np.maximum(sxx[has] / n[has] - mean[has] ** 2, 0.0))
    umean[has] = su[has] / n[has]

    out["xco2_mean"] = (mean + SHIFT).astype(np.float32).reshape(nlat, nlon)
    out["xco2_std"] = std.astype(np.float32).reshape(nlat, nlon)
    out["n_obs"] = n.astype(np.int32).reshape(nlat, nlon)
    out["xco2_unc_mean"] = umean.astype(np.float32).reshape(nlat, nlon)
    return out


def aggregate(ds: xr.Dataset) -> xr.Dataset:
    """Gộp các lưới ngày (chiều ``time``) thành một lưới: trung bình có trọng số ``n_obs``, độ
    lệch chuẩn gộp, tổng ``n_obs``, thêm ``n_days`` = số ngày có dữ liệu ở mỗi ô."""
    n = ds["n_obs"].astype(np.float64)
    ntot = n.sum("time")
    m = (ds["xco2_mean"] - SHIFT).astype(np.float64)
    s2 = ds["xco2_std"].astype(np.float64) ** 2
    sx = (m * n).sum("time", skipna=True)
    sxx = ((s2 + m**2) * n).sum("time", skipna=True)
    su = (ds["xco2_unc_mean"].astype(np.float64) * n).sum("time", skipna=True)
    has = ntot > 0
    mean = (sx / ntot).where(has)
    var = (sxx / ntot - mean**2).clip(min=0)
    return xr.Dataset(
        {
            "xco2_mean": (mean + SHIFT).astype(np.float32),
            "xco2_std": np.sqrt(var).where(has).astype(np.float32),
            "n_obs": ntot.astype(np.int32),
            "xco2_unc_mean": (su / ntot).where(has).astype(np.float32),
            "n_days": (n > 0).sum("time").astype(np.int32),
        }
    )
