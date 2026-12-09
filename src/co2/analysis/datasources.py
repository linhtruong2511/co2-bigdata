"""
Đọc các nguồn dữ liệu đầu vào cho quy trình xử lý.

  1. Quan trắc trạm theo giờ  – nguồn "db" (Parquet số đo trạm trên S3, do `co2.stations process` ghi)
                                hoặc "file:<tên>.csv" (định dạng TEDP trong inputs/stations/)
                                hoặc "job:<id>" (kết quả tác vụ khôi phục dữ liệu thiếu)
  2. Toạ độ trạm              – bảng Postgres `stations` (+ inputs/station_meta/*.csv bổ sung)
  3. CO2 đo bằng máy cầm tay  – inputs/ground_mobile/*.csv
  4. XCO2 vệ tinh             – inputs/xco2/*.csv và/hoặc sounding GeoParquet trên S3 (OCO-2)
Đơn vị CO tại trạm: µg/m³ (như dữ liệu TEDP). CO máy cầm tay: ppm.

Khác legacy: "db" không còn là bảng `co2_station_measurements` mà là Parquet theo trạm (dạng dọc
`time, station_id, parameter, value, unit, qc_flag`), được xoay thành bảng rộng CO/NO2/O3/SO2; chỉ lấy
`qc_flag <= max_qc` (mặc định 1, như `/stations/{code}/measurements`). Giờ của nguồn "db" là UTC
(không múi giờ), giống legacy.
"""

import contextlib
import functools
import glob
import os
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd

from co2 import domain

from .paths import input_dir, job_dir, safe_name

POLLUTANTS = ["CO", "NO2", "O3", "SO2"]
CO2_SATURATION_PPM = 2400  # máy cầm tay chạm trần thang đo (2501–2507 ppm lặp lại)
_SOUNDING_SPECS = [domain.SOURCES[s] for s in domain.SOUNDING_SOURCES]
# Tên chuẩn của vệ tinh theo cách người dùng/CSV viết (khóa: chữ hoa, bỏ khoảng trắng). Lấy từ bảng
# nguồn (`domain.SOURCES`): OCO-2, GOSAT-2, ACOS GOSAT, OCO-3; "GOSAT" chung chỉ có trong CSV tải lên.
SAT_NAMES = {
    "GOSAT": "GOSAT",
    **{
        key: spec.label
        for spec in _SOUNDING_SPECS
        for key in (spec.source.upper(), spec.label.upper().replace(" ", ""), spec.label)
    },
}
# Nguồn vệ tinh có trong kho sounding của nền tảng (partition `source=`): nhãn → `source`.
LAKE_SOURCES = {spec.label: spec.source for spec in _SOUNDING_SPECS}
DEFAULT_MAX_QC = 1


def _clean_cols(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = [str(c).strip().lstrip("﻿") for c in df.columns]
    return df


def _read_csv(path: str, **kw) -> pd.DataFrame:
    for enc in ("utf-8-sig", "cp1258", "latin-1"):
        try:
            return _clean_cols(pd.read_csv(path, encoding=enc, low_memory=False, **kw))
        except UnicodeDecodeError:
            continue
    return _clean_cols(pd.read_csv(path, low_memory=False, **kw))


# ============================================================================
# KHO DỮ LIỆU CỦA NỀN TẢNG (S3 + Postgres) – import trễ để module nhẹ và test không cần Docker
# ============================================================================
# Thời gian chờ kết nối tới kho khi dựng màn Tổng quan: hạ tầng tắt thì phải báo lỗi trong vài giây,
# không để giao diện treo hàng phút (mặc định botocore thử lại ~20 s mỗi lệnh, psycopg chờ ~130 s); .
CONNECT_TIMEOUT_S = 3


@functools.lru_cache(maxsize=1)
def _fs():
    """Filesystem S3 riêng của phân hệ: timeout kết nối ngắn, không thử lại (khác `get_filesystem`)."""
    import s3fs

    from co2.storage.s3 import storage_options

    opts = storage_options()
    config = {
        **opts.get("config_kwargs", {}),
        "connect_timeout": CONNECT_TIMEOUT_S,
        "retries": {"max_attempts": 1},
    }
    return s3fs.S3FileSystem(**{**opts, "config_kwargs": config}, skip_instance_cache=True)


@functools.lru_cache(maxsize=1)
def _pg_engine():
    from co2.storage.db import make_engine

    return make_engine(connect_args={"connect_timeout": CONNECT_TIMEOUT_S})


def _station_parquet_files() -> list[str]:
    from co2.storage import paths

    fs = _fs()
    prefix = f"{paths.PROCESSED}/stations/measurements"
    fs.invalidate_cache(prefix)
    return sorted(p for p in fs.find(prefix) if p.endswith(".parquet"))


def db_available() -> bool:
    """Kho trạm có sẵn khi S3 đọc được và có ít nhất một tệp số đo."""
    try:
        return bool(_station_parquet_files())
    except Exception:  # noqa: BLE001 – S3 tắt/chưa cấu hình chỉ có nghĩa là "chưa có kho", không phải lỗi
        return False


def _db_station_meta() -> pd.DataFrame:
    from sqlalchemy import text

    q = text(
        "SELECT station_code, name, latitude, longitude FROM stations "
        "WHERE latitude IS NOT NULL AND longitude IS NOT NULL"
    )
    with _pg_engine().connect() as c:
        d = pd.DataFrame(c.execute(q).fetchall(), columns=["stationCode", "name", "lat", "lon"])
    return d


# ============================================================================
# 1-2. TRẠM
# ============================================================================
def load_station_meta() -> pd.DataFrame:
    """stationCode, name, lat, lon – từ CSDL, bổ sung/ghi đè bởi file inputs/station_meta/*.csv."""
    frames = []
    with contextlib.suppress(Exception):  # CSDL không sẵn sàng: vẫn dùng được file CSV
        frames.append(_db_station_meta())
    for p in sorted(glob.glob(os.path.join(input_dir("station_meta"), "*.csv"))):
        d = _read_csv(p)
        lon_col = next(
            (c for c in ("longitude", "longtitude", "lon", "Kinh do") if c in d.columns), None
        )
        lat_col = next((c for c in ("latitude", "lat", "Vi do") if c in d.columns), None)
        code_col = next(
            (c for c in ("stationCode", "station_code", "code") if c in d.columns), None
        )
        if not (lon_col and lat_col and code_col):
            continue
        name_col = next(
            (c for c in ("stationName", "station_name", "name") if c in d.columns), code_col
        )
        frames.append(
            pd.DataFrame(
                {
                    "stationCode": d[code_col].astype(str),
                    "name": d[name_col],
                    "lat": pd.to_numeric(d[lat_col], errors="coerce"),
                    "lon": pd.to_numeric(d[lon_col], errors="coerce"),
                }
            )
        )
    frames = [f for f in frames if len(f)]
    if not frames:
        return pd.DataFrame(columns=["stationCode", "name", "lat", "lon"])
    m = pd.concat(frames, ignore_index=True).dropna(subset=["lat", "lon"])
    return m.drop_duplicates("stationCode", keep="last").reset_index(drop=True)


def list_station_sources() -> list[dict[str, Any]]:
    out = [
        {
            "id": "db",
            "label": "Kho dữ liệu trạm của nền tảng (Parquet trên S3)",
            "available": db_available(),
        }
    ]
    for p in sorted(glob.glob(os.path.join(input_dir("stations"), "*.csv"))):
        out.append(
            {
                "id": "file:" + os.path.basename(p),
                "label": f"File {os.path.basename(p)}",
                "available": True,
                "size_mb": round(os.path.getsize(p) / 1048576, 1),
            }
        )
    pattern = os.path.join(job_dir(), "*", "du_lieu_khoi_phuc_TEDP.csv")
    for p in sorted(glob.glob(pattern), reverse=True):
        jid = os.path.basename(os.path.dirname(p))
        out.append(
            {
                "id": "job:" + jid,
                "label": f"Dữ liệu đã khôi phục – tác vụ {jid}",
                "available": True,
                "size_mb": round(os.path.getsize(p) / 1048576, 1),
            }
        )
    return out


def _file_cache(path: str) -> pd.DataFrame:
    """Đọc CSV TEDP (có thể ~70 MB) một lần, lưu bản Parquet thu gọn để các lần sau nhanh."""
    cdir = os.path.join(os.path.dirname(path), ".cache")
    os.makedirs(cdir, exist_ok=True)
    cp = os.path.join(cdir, os.path.basename(path) + ".parquet")
    if os.path.exists(cp) and os.path.getmtime(cp) >= os.path.getmtime(path):
        return pd.read_parquet(cp)
    d = _read_csv(path)
    code = next((c for c in ("stationCode", "station_code") if c in d.columns), None)
    tcol = next((c for c in ("getTime", "time", "datetime") if c in d.columns), None)
    if code is None or tcol is None:
        raise ValueError(
            f"{os.path.basename(path)}: cần cột stationCode và getTime (hoặc station_code, time)"
        )
    out = pd.DataFrame(
        {
            "stationCode": d[code].astype(str),
            "time": pd.to_datetime(d[tcol], errors="coerce", utc=True).dt.tz_localize(None),
        }
    )
    for p in POLLUTANTS:
        src = next((c for c in (p, p.lower()) if c in d.columns), None)
        out[p] = pd.to_numeric(d[src], errors="coerce") if src else np.nan
    out = out.dropna(subset=["time"])
    out.to_parquet(cp, index=False)
    return out


def _load_station_db(
    stations: list[str] | None, start: str | None, end: str | None, max_qc: int
) -> pd.DataFrame:
    from co2.storage.parquet_io import read_parquet

    files = _station_parquet_files()
    if not files:
        raise RuntimeError("Kho dữ liệu trạm chưa có số đo (chạy `python -m co2.stations process`)")
    if stations:
        wanted = {f"station_id={s}" for s in stations}
        files = [f for f in files if any(seg in wanted for seg in f.split("/"))]
    cols = ["time", "station_id", "parameter", "value", "qc_flag"]
    want = [p.lower() for p in POLLUTANTS]
    frames = []
    for f in files:
        d = read_parquet(f, columns=cols)
        d = d[d["parameter"].isin(want) & (d["qc_flag"] <= max_qc)]
        if len(d):
            frames.append(d)
    if not frames:
        return pd.DataFrame(columns=["stationCode", "time", *POLLUTANTS])
    d = pd.concat(frames, ignore_index=True)
    d["time"] = pd.to_datetime(d["time"], utc=True).dt.tz_localize(None)
    if start:
        d = d[d["time"] >= _utc(start)]
    if end:
        d = d[d["time"] <= _utc(end)]
    wide = d.pivot_table(
        index=["station_id", "time"], columns="parameter", values="value", aggfunc="mean"
    ).reset_index()
    wide = wide.rename(columns={"station_id": "stationCode", **{p.lower(): p for p in POLLUTANTS}})
    return wide


def load_station_hourly(
    source: str = "db",
    stations: list[str] | None = None,
    start: str | None = None,
    end: str | None = None,
    max_qc: int = DEFAULT_MAX_QC,
) -> pd.DataFrame:
    """Bảng dài: stationCode, time (giờ, không múi giờ), CO, NO2, O3, SO2 (µg/m³)."""
    if source == "db":
        d = _load_station_db(stations, start, end, max_qc)
    elif source.startswith(("file:", "job:")):
        if source.startswith("file:"):
            p = os.path.join(input_dir("stations"), safe_name(source[5:]))
        else:  # kết quả của tác vụ khôi phục dữ liệu thiếu
            p = os.path.join(job_dir(), safe_name(source[4:]), "du_lieu_khoi_phuc_TEDP.csv")
        if not os.path.exists(p):
            raise FileNotFoundError(f"Không thấy file trạm {p}")
        d = _file_cache(p)
        if stations:
            d = d[d["stationCode"].isin(stations)]
        if start:
            d = d[d["time"] >= pd.Timestamp(start)]
        if end:
            d = d[d["time"] <= pd.Timestamp(end)]
    else:
        raise ValueError(f"Nguồn dữ liệu trạm không hợp lệ: {source}")
    d = d.copy()
    for p in POLLUTANTS:
        if p not in d.columns:
            d[p] = np.nan
    return d[["stationCode", "time", *POLLUTANTS]].reset_index(drop=True)


def _utc(v: str) -> pd.Timestamp:
    t = pd.Timestamp(v)
    return (t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")).tz_localize(None)


def station_inventory(source: str = "db") -> pd.DataFrame:
    """Thống kê nhanh theo trạm: số bản ghi, thời gian đầu/cuối, tỷ lệ có CO (theo giờ)."""
    d = load_station_hourly(source)
    if d.empty:
        return pd.DataFrame(columns=["stationCode", "n", "start", "end", "co_cover"])
    d["h"] = d["time"].dt.floor("h")
    g = d.groupby("stationCode")
    inv = g.agg(n=("h", "nunique"), start=("h", "min"), end=("h", "max")).reset_index()
    co = d[d["CO"].notna() & (d["CO"] > 0)].groupby("stationCode")["h"].nunique()
    for p in POLLUTANTS:
        inv[f"n_{p}"] = (
            inv["stationCode"]
            .map(d[d[p].notna()].groupby("stationCode")["h"].nunique())
            .fillna(0)
            .astype(int)
        )
    span = ((inv["end"] - inv["start"]).dt.total_seconds() / 3600 + 1).clip(lower=1)
    inv["co_cover"] = (inv["stationCode"].map(co).fillna(0) / span).round(3)
    meta = load_station_meta()
    inv = inv.merge(meta, on="stationCode", how="left")
    return inv.sort_values("n", ascending=False).reset_index(drop=True)


# ============================================================================
# 3. MÁY CẦM TAY
# ============================================================================
def load_ground_mobile(drop_saturated: bool = True) -> pd.DataFrame:
    """Gộp mọi CSV trong inputs/ground_mobile/. Trả về STT, lon, lat, CO (ppm), co2 (ppm), T, RH, WS, datetime."""
    files = sorted(glob.glob(os.path.join(input_dir("ground_mobile"), "*.csv")))
    if not files:
        raise FileNotFoundError("Chưa có dữ liệu CO2 đo bằng máy (inputs/ground_mobile/*.csv)")
    frames = []
    for i, p in enumerate(files):
        d = _read_csv(p)
        if "datetime" in d.columns:
            dt = pd.to_datetime(d["datetime"], errors="coerce")
        elif "time" in d.columns and "Ngày tháng" not in d.columns:
            dt = pd.to_datetime(d["time"], errors="coerce")
        else:
            tg = (
                d["Thời gian"]
                .astype(str)
                .str.upper()
                .str.replace("H", ":", regex=False)
                .str.rstrip(":")
            )
            tg = tg.where(tg.str.contains(":"), tg + ":00")
            dt = pd.to_datetime(d["Ngày tháng"].astype(str) + " " + tg, errors="coerce")
        g = pd.DataFrame(
            {
                "STT": d["STT"] if "STT" in d.columns else np.arange(len(d)) + 1,
                "lon": pd.to_numeric(d.get("lon"), errors="coerce"),
                "lat": pd.to_numeric(d.get("lat"), errors="coerce"),
                "CO": pd.to_numeric(d.get("CO"), errors="coerce"),
                "co2": pd.to_numeric(d.get("co2", d.get("CO2")), errors="coerce"),
                "T": pd.to_numeric(d.get("T"), errors="coerce"),
                "RH": pd.to_numeric(d.get("RH"), errors="coerce"),
                "WS": pd.to_numeric(d.get("WS"), errors="coerce"),
                "datetime": dt,
                "file": os.path.basename(p),
            }
        )
        if len(files) > 1:
            g["STT"] = g["STT"].astype(str) + f"@{i}"
        frames.append(g)
    gm = pd.concat(frames, ignore_index=True).dropna(subset=["co2", "datetime"])
    gm["saturated"] = gm["co2"] >= CO2_SATURATION_PPM
    if drop_saturated:
        gm = gm[~gm["saturated"]]
    gm["month"] = gm["datetime"].dt.month
    gm["decimal_year"] = (
        gm["datetime"].dt.year + (gm["month"] - 1) / 12.0 + gm["datetime"].dt.day / 365.0
    )
    return gm.reset_index(drop=True)


# ============================================================================
# 4. XCO2 VỆ TINH
# ============================================================================
def _lake_files(label: str, start: str | None, end: str | None) -> list[str]:
    """Tệp sounding của một vệ tinh trong kho, lọc theo ngày trong tên tệp (`part-YYYYMMDD.parquet`)."""
    from co2.storage import paths

    prefix = f"{paths.soundings_root()}/source={LAKE_SOURCES[label]}"
    fs = _fs()
    fs.invalidate_cache(prefix)
    files = sorted(p for p in fs.find(prefix) if p.endswith(".parquet"))
    lo = pd.Timestamp(start).date() if start else date.min
    # tệp ngày D có thể chứa sounding 23:59:59 của D-1 → nới 1 ngày ở cuối cửa sổ; bước lọc theo
    # `time` ở `load_xco2` mới cắt chính xác
    hi = pd.Timestamp(end).date() + timedelta(days=1) if end else date.max
    keep = []
    for f in files:
        stem = os.path.basename(f)[len("part-") : -len(".parquet")]
        try:
            day = date(int(stem[:4]), int(stem[4:6]), int(stem[6:8]))
        except ValueError:
            continue
        if lo <= day <= hi:
            keep.append(f)
    return keep


def xco2_inventory() -> dict[str, Any]:
    out: dict[str, Any] = {"csv": [], "parquet": {}}
    for p in sorted(glob.glob(os.path.join(input_dir("xco2"), "*.csv"))):
        try:
            d = _read_csv(
                p, usecols=lambda c: str(c).strip().lstrip("﻿") in ("source", "time", "year")
            )
            out["csv"].append(
                {
                    "file": os.path.basename(p),
                    "rows": len(d),
                    "sources": d["source"].value_counts().to_dict() if "source" in d else {},
                }
            )
        except Exception as e:  # noqa: BLE001 – tệp lỗi vẫn được liệt kê kèm lý do để người dùng biết
            out["csv"].append({"file": os.path.basename(p), "error": str(e)})
    for label in LAKE_SOURCES:
        try:
            out["parquet"][label] = len(_lake_files(label, None, None))
        except Exception:  # noqa: BLE001 – kho không đọc được: báo 0 tệp thay vì làm sập màn Tổng quan
            out["parquet"][label] = 0
    return out


def _read_lake(
    label: str, start: str | None, end: str | None, good_quality_only: bool
) -> pd.DataFrame:
    import geopandas as gpd

    fs = _fs()
    frames = []
    for f in _lake_files(label, start, end):
        with fs.open(f, "rb") as fh:
            g = gpd.read_parquet(fh)
        if good_quality_only and "xco2_quality_flag" in g.columns:
            g = g[g["xco2_quality_flag"] == 0]
        frames.append(
            pd.DataFrame(
                {
                    "source": label,
                    "time": g["time"].to_numpy(),
                    "latitude": g.geometry.y.to_numpy(),
                    "longitude": g.geometry.x.to_numpy(),
                    "xco2": g["xco2"].to_numpy(),
                }
            )
        )
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def load_xco2(
    sources: list[str] | None = None,
    origin: str = "csv",
    bbox: list[float] | None = None,
    start: str | None = None,
    end: str | None = None,
    good_quality_only: bool = False,
) -> pd.DataFrame:
    """Trả về source, time, latitude, longitude, xco2, year, month, day (bảng gộp nhiều vệ tinh)."""
    want = {SAT_NAMES.get(s, s) for s in (sources or [*LAKE_SOURCES, "GOSAT"])}
    frames = []
    if origin in ("csv", "both"):
        for p in sorted(glob.glob(os.path.join(input_dir("xco2"), "*.csv"))):
            d = _read_csv(p)
            if "source" not in d.columns:
                d["source"] = "OCO-2"
            d["source"] = (
                d["source"].astype(str).map(lambda s: SAT_NAMES.get(s.upper().replace(" ", ""), s))
            )
            if good_quality_only and "quality_flag" in d.columns:
                d = d[pd.to_numeric(d["quality_flag"], errors="coerce").fillna(0) == 0]
            frames.append(d[["source", "time", "latitude", "longitude", "xco2"]])
    if origin in ("parquet", "both"):
        for label in LAKE_SOURCES:  # "parquet" nay là kho sounding của nền tảng
            if label not in want:
                continue
            d = _read_lake(label, start, end, good_quality_only)
            if len(d):
                frames.append(d)
    frames = [f for f in frames if len(f)]
    if not frames:
        raise FileNotFoundError("Chưa có dữ liệu XCO2 (inputs/xco2/*.csv hoặc kho sounding)")
    x = pd.concat(frames, ignore_index=True)
    x = x[x["source"].isin(want)].copy()
    t = x["time"]
    if pd.api.types.is_numeric_dtype(t):  # OCO-2 Lite: giây kể từ 1970
        x["time"] = pd.to_datetime(t, unit="s", errors="coerce")
    else:
        x["time"] = pd.to_datetime(t, errors="coerce", utc=True).dt.tz_localize(None)
    x["latitude"] = pd.to_numeric(x["latitude"], errors="coerce")
    x["longitude"] = pd.to_numeric(x["longitude"], errors="coerce")
    x["xco2"] = pd.to_numeric(x["xco2"], errors="coerce")
    x = x.dropna(subset=["time", "latitude", "longitude", "xco2"])
    x = x[(x["xco2"] > 300) & (x["xco2"] < 500)]
    if bbox:
        x = x[x["longitude"].between(bbox[0], bbox[2]) & x["latitude"].between(bbox[1], bbox[3])]
    if start:
        x = x[x["time"] >= pd.Timestamp(start)]
    if end:
        x = x[x["time"] <= pd.Timestamp(end)]
    x = x.drop_duplicates(subset=["time", "latitude", "longitude", "source"])
    x["year"], x["month"], x["day"] = x["time"].dt.year, x["time"].dt.month, x["time"].dt.day
    return x.reset_index(drop=True)


# ============================================================================
# TỔNG HỢP CHO GIAO DIỆN
# ============================================================================
def list_input_files(kind: str) -> list[dict[str, Any]]:
    d = input_dir(kind)
    out = []
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        if os.path.isfile(p) and not f.startswith("."):
            out.append(
                {
                    "name": f,
                    "size": os.path.getsize(p),
                    "modified": pd.Timestamp(os.path.getmtime(p), unit="s").isoformat(),
                }
            )
    return out


def qlabel(ts: pd.Series) -> pd.Series:
    return "Q" + ((ts.dt.month - 1) // 3 + 1).astype(str) + "-" + ts.dt.year.astype(str)
