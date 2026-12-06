"""M4.7 Collocator: ghép mỗi sounding với (a) biến phụ trợ ERA5 trên ô lưới của nó và
(b) trạm quan trắc gần nhất trong bán kính R km, lấy trung bình ±T giờ quanh giờ đo.

Bảng ra giữ **mọi** sounding; cột trạm để trống khi không có trạm trong R hoặc trạm không có dữ liệu
hợp lệ (qc_flag = 0) trong cửa sổ; `has_station` cho biết dòng nào dùng được cho huấn luyện.
Dữ liệu trạm chỉ là đặc trưng phụ trợ (chỉ thị nguồn đốt nhiên liệu), không dùng làm nhãn XCO2.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import xarray as xr

import aux_regrid
import gridding
from config import STATION_FEATURE_PARAMS, CollocParams, Params

EPOCH = pd.Timestamp("1970-01-01", tz="UTC")
EARTH_RADIUS_KM = 6371.0088

SOUNDING_COLS = ["sounding_id", "time", "lat", "lon", "xco2", "xco2_uncertainty",
                 "xco2_quality_flag", "source", "version"]


def hour_key(t) -> np.ndarray:
    """Giờ tròn gần nhất (UTC) dưới dạng số nguyên giờ kể từ epoch."""
    sec = (pd.DatetimeIndex(t) - EPOCH).total_seconds().to_numpy()
    return np.round(sec / 3600).astype(np.int64)


def haversine_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    la1, lo1, la2, lo2 = (np.radians(np.asarray(x, float)) for x in (lat1, lon1, lat2, lon2))
    a = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))


def station_window_features(meas: pd.DataFrame, window_hours: int,
                            params: tuple = STATION_FEATURE_PARAMS) -> pd.DataFrame:
    """meas: station_id, time (UTC), parameter, value (chỉ bản ghi hợp lệ).

    Trả về bảng chỉ mục (station_id, hour) với st_<chỉ tiêu> = trung bình các giờ trong cửa sổ
    [h − T, h + T] (bỏ qua giờ thiếu) và st_n_hours = số giờ có dữ liệu trong cửa sổ.
    """
    cols = [f"st_{p}" for p in params] + ["st_n_hours"]
    m = meas[meas["parameter"].isin(params)]
    if m.empty:
        return pd.DataFrame(columns=cols, index=pd.MultiIndex.from_arrays([[], []], names=["station_id", "hour"]))
    m = m.assign(hour=hour_key(m["time"]))
    win = 2 * window_hours + 1
    parts = []
    for sid, g in m.groupby("station_id"):
        wide = g.pivot_table(index="hour", columns="parameter", values="value", aggfunc="mean")
        wide = wide.reindex(pd.RangeIndex(wide.index.min(), wide.index.max() + 1)).reindex(columns=list(params))
        feat = wide.rolling(win, center=True, min_periods=1).mean()
        feat.columns = [f"st_{c}" for c in feat.columns]
        feat["st_n_hours"] = wide.notna().any(axis=1).astype(float).rolling(
            win, center=True, min_periods=1).sum()
        feat["station_id"] = sid
        feat.index.name = "hour"
        parts.append(feat.reset_index())
    return pd.concat(parts, ignore_index=True).set_index(["station_id", "hour"])


def lookup_aux(aux: xr.Dataset, times, iy: np.ndarray, ix: np.ndarray) -> dict[str, np.ndarray]:
    """Giá trị các biến phụ trợ tại ô (iy, ix) của ngày UTC của từng sounding; NaN nếu thiếu ngày."""
    days = pd.DatetimeIndex(times).tz_convert("UTC").tz_localize(None).floor("D").to_numpy("datetime64[ns]")
    atime = aux["time"].values.astype("datetime64[ns]")
    pos = np.clip(np.searchsorted(atime, days), 0, len(atime) - 1)
    ok = atime[pos] == days
    out = {}
    for v in aux_regrid.OUT_VARS:
        arr = aux[v].values
        out[v] = np.where(ok, arr[pos, iy, ix], np.nan).astype(np.float32)
    return out


def collocate(snd: pd.DataFrame, stations: pd.DataFrame, feats: pd.DataFrame, aux: xr.Dataset | None,
              p: Params, cp: CollocParams, params: tuple = STATION_FEATURE_PARAMS) -> pd.DataFrame:
    """snd: sounding đã QC (cột SOUNDING_COLS, time UTC). stations: station_id, latitude, longitude."""
    out = snd[[c for c in SOUNDING_COLS if c in snd.columns]].reset_index(drop=True).copy()
    lat, lon = out["lat"].to_numpy(float), out["lon"].to_numpy(float)
    iy, ix = gridding.cell_index(lat, lon, p)
    out["cell_iy"], out["cell_ix"] = iy.astype(np.int32), ix.astype(np.int32)

    if aux is not None:
        for v, arr in lookup_aux(aux, out["time"], iy, ix).items():
            out[v] = arr
    else:
        for v in aux_regrid.OUT_VARS:
            out[v] = np.float32(np.nan)

    n = len(out)
    st_cols = [f"st_{c}" for c in params] + ["st_n_hours"]
    st = stations.dropna(subset=["latitude", "longitude"])
    if len(feats):
        st = st[st["station_id"].isin(feats.index.get_level_values(0).unique())]
    if n == 0 or st.empty:
        out["nearest_station_km"] = np.float64(np.nan)
        out["station_id"], out["station_dist_km"], out["has_station"] = None, np.nan, False
        for c in st_cols:
            out[c] = np.nan
        return out

    d = haversine_km(lat[:, None], lon[:, None], st["latitude"].to_numpy()[None, :],
                     st["longitude"].to_numpy()[None, :])
    k = d.argmin(axis=1)
    dmin = d[np.arange(n), k]
    matched = dmin <= cp.radius_km
    sid = st["station_id"].to_numpy()[k]

    f = feats.reindex(pd.MultiIndex.from_arrays([sid, hour_key(out["time"])]))
    out["nearest_station_km"] = dmin
    out["station_id"] = np.where(matched, sid, None)
    out["station_dist_km"] = np.where(matched, dmin, np.nan)
    for c in st_cols:
        out[c] = np.where(matched, f[c].to_numpy(float), np.nan)
    out["st_n_hours"] = out["st_n_hours"].fillna(0)
    out["has_station"] = matched & (out["st_n_hours"].to_numpy() > 0)
    return out
