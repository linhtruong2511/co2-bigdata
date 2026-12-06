"""Chuẩn hóa một CSV số đo trạm (dạng rộng, giờ địa phương) thành bảng dài, giờ UTC.

Hàm thuần: không I/O ngoài việc đọc tệp được đưa vào. Dữ liệu gốc không bị sửa; đổi quy tắc
(``StationParams``) chỉ cần chuẩn hóa lại từ RAW.

Đầu ra (khóa duy nhất ``(station_id, parameter, time)``):
``time (UTC) | station_id | parameter | value_raw | value | unit | qc_flag`` (0 hợp lệ,
1 nghi ngờ, 2 loại). Ô thiếu không sinh dòng; giá trị sai khoảng vẫn được giữ kèm ``qc_flag``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from co2.stations.params import (
    DEFAULT_PARAMS,
    MET_GROUP,
    MISSING_TOKENS,
    PARAMETER_COLUMNS,
    QC_RANGES,
    StationParams,
)

MEASUREMENT_COLUMNS = ["time", "station_id", "parameter", "value_raw", "value", "unit", "qc_flag"]
META_COLUMNS = ("stationId", "stationCode", "stationName", "getTime")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"


@dataclass(frozen=True)
class NormalizeStats:
    n_rows: int
    n_flag1: int
    n_flag2: int
    n_dup_dropped: int
    n_non_numeric: int
    n_bad_time: int
    n_unit_fixed: int
    ignored_columns: tuple[str, ...]


def _empty() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": pd.Series(dtype="datetime64[ns, UTC]"),
            "station_id": pd.Series(dtype=object),
            "parameter": pd.Series(dtype=object),
            "value_raw": pd.Series(dtype="float64"),
            "value": pd.Series(dtype="float64"),
            "unit": pd.Series(dtype=object),
            "qc_flag": pd.Series(dtype="int8"),
        }
    )[MEASUREMENT_COLUMNS]


def _qc_flags(m: pd.DataFrame) -> np.ndarray:
    par = m["parameter"]
    ok_lo = par.map({p: v[1][0] for p, v in QC_RANGES.items()}).to_numpy(float)
    ok_hi = par.map({p: v[1][1] for p, v in QC_RANGES.items()}).to_numpy(float)
    ab_lo = par.map({p: v[2][0] for p, v in QC_RANGES.items()}).to_numpy(float)
    ab_hi = par.map({p: v[2][1] for p, v in QC_RANGES.items()}).to_numpy(float)
    v = m["value"].to_numpy(float)
    flag = np.zeros(len(m), np.int8)
    flag[(v < ok_lo) | (v > ok_hi)] = 1
    flag[(v < ab_lo) | (v > ab_hi)] = 2
    bad_t = m.loc[(par == "pressure") & (flag == 2), "time"]
    if len(bad_t):
        grp = par.isin(MET_GROUP).to_numpy() & m["time"].isin(bad_t).to_numpy()
        flag[grp] = np.maximum(flag[grp], 1)
    return flag


def normalize_measurements(
    path: str | Path, params: StationParams = DEFAULT_PARAMS
) -> tuple[pd.DataFrame, NormalizeStats]:
    """Đọc ``path`` và trả ``(bảng dài, thống kê)``; sắp theo ``(time, parameter)``.

    ``ValueError`` nếu thiếu cột ``stationCode``/``getTime`` hoặc tệp chứa nhiều trạm.
    """
    p = Path(path)
    df = pd.read_csv(p, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    df.columns = [str(c).strip() for c in df.columns]
    for need in ("stationCode", "getTime"):
        if need not in df.columns:
            raise ValueError(f"{p.name}: thiếu cột bắt buộc {need}")
    ignored = tuple(c for c in df.columns if c not in META_COLUMNS and c not in PARAMETER_COLUMNS)

    codes = {c.strip() for c in df["stationCode"] if c.strip()}
    if len(codes) > 1:
        raise ValueError(f"{p.name}: tệp chứa nhiều trạm ({', '.join(sorted(codes))})")
    if df.empty:
        return _empty(), NormalizeStats(0, 0, 0, 0, 0, 0, 0, ignored)
    if not codes:
        raise ValueError(f"{p.name}: không có mã trạm (cột stationCode trống)")
    station_id = next(iter(codes))

    local = pd.to_datetime(df["getTime"].str.strip(), format=TIME_FORMAT, errors="coerce")
    bad_time = local.isna()
    n_bad_time = int(bad_time.sum())
    df, local = df[~bad_time], local[~bad_time]
    utc = local.dt.tz_localize(params.tz).dt.tz_convert("UTC")
    day = local.dt.normalize()  # ngày ĐỊA PHƯƠNG, dùng để nhận đơn vị CO

    frames, seen, n_non_numeric = [], set(), 0
    for col in df.columns:
        param = PARAMETER_COLUMNS.get(col)
        if param is None or param in seen:  # cột lạ hoặc trùng chỉ tiêu (Độ ẩm / RH): cột đầu thắng
            continue
        seen.add(param)
        raw = df[col].str.strip()
        present = ~raw.str.lower().isin(MISSING_TOKENS)
        val = pd.to_numeric(raw.where(present), errors="coerce")
        val = val.where(np.isfinite(val))
        n_non_numeric += int((present & val.isna()).sum())
        keep = val.notna()
        frames.append(
            pd.DataFrame(
                {
                    "time": utc[keep],
                    "_day": day[keep],
                    "station_id": station_id,
                    "parameter": param,
                    "value_raw": val[keep].astype(float),
                }
            )
        )
    if not frames:
        return _empty(), NormalizeStats(0, 0, 0, 0, n_non_numeric, n_bad_time, 0, ignored)
    m = pd.concat(frames, ignore_index=True)
    n_before = len(m)
    m = m.drop_duplicates(["time", "parameter"], keep="last")
    n_dup = n_before - len(m)
    if m.empty:
        return _empty(), NormalizeStats(0, 0, 0, n_dup, n_non_numeric, n_bad_time, 0, ignored)

    # Đơn vị CO theo ngày địa phương: trung vị trong (0, ngưỡng) -> mg/m³ -> nhân về µg/m³.
    is_co = m["parameter"] == "co"
    med = m["value_raw"].where(is_co).groupby(m["_day"]).transform("median")
    fixed = is_co & (med > 0) & (med < params.co_unit_threshold)
    m["value"] = m["value_raw"].where(~fixed, m["value_raw"] * params.co_unit_factor)
    m["unit"] = m["parameter"].map({k: v[0] for k, v in QC_RANGES.items()})
    m["qc_flag"] = _qc_flags(m)
    # CO còn quá thấp sau quy đổi (vd ngày trung vị ~21 không bị coi là mg/m³): nghi ngờ, không loại.
    suspect = is_co & (m["value"] < params.co_suspect_below) & (m["qc_flag"] == 0)
    m.loc[suspect, "qc_flag"] = 1

    m = m.sort_values(["time", "parameter"]).reset_index(drop=True)
    m["time"] = m["time"].astype("datetime64[ns, UTC]")
    out = m[MEASUREMENT_COLUMNS]
    stats = NormalizeStats(
        n_rows=len(out),
        n_flag1=int((out["qc_flag"] == 1).sum()),
        n_flag2=int((out["qc_flag"] == 2).sum()),
        n_dup_dropped=n_dup,
        n_non_numeric=n_non_numeric,
        n_bad_time=n_bad_time,
        n_unit_fixed=int(fixed.sum()),
        ignored_columns=ignored,
    )
    return out, stats
