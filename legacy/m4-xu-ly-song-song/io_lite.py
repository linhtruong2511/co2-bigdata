"""M4.2 Reader: đọc một tệp Lite (OCO-2/ACOS) và cắt AOI sớm.

Chỉ đọc latitude/longitude trước, rồi đọc các biến còn lại tại chỉ số trong AOI.
"""
from __future__ import annotations

from pathlib import Path

import h5py
import numpy as np
import pandas as pd

from subset import aoi_mask

COLUMNS = ["xco2", "xco2_uncertainty", "xco2_quality_flag"]


def read_lite(path: Path, var_map: dict, aoi: tuple) -> tuple[pd.DataFrame, int]:
    """Trả về (DataFrame sounding trong AOI, tổng số sounding của tệp)."""
    with h5py.File(path, "r") as f:
        lat = f[var_map["latitude"]][:]
        lon = f[var_map["longitude"]][:]
        n_total = int(lat.size)
        idx = np.flatnonzero(aoi_mask(lat, lon, aoi))

        def take(name: str) -> np.ndarray:
            ds = f[var_map[name]]
            if idx.size == 0:
                return np.empty(0, dtype=ds.dtype)
            if idx.size > 0.2 * n_total:   # chọn nhiều: đọc cả mảng rồi cắt nhanh hơn
                return ds[:][idx]
            return ds[idx]                 # chỉ số tăng dần nên h5py chấp nhận

        data = {
            "time": pd.to_datetime(take("time"), unit="s", utc=True),
            "lat": lat[idx],
            "lon": lon[idx],
        }
        for c in COLUMNS:
            data[c] = take(c)
        if "sounding_id" in f:
            sid = f["sounding_id"]
            data["sounding_id"] = sid[:][idx] if idx.size else np.empty(0, sid.dtype)
    return pd.DataFrame(data), n_total
