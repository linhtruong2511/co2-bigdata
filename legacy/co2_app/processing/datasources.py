"""
Đọc các nguồn dữ liệu đầu vào cho quy trình xử lý.

  1. Quan trắc trạm theo giờ  – nguồn "db" (bảng co2_station_measurements, nạp qua "Quản lý Trạm mặt đất")
                                hoặc "file:<tên>.csv" (định dạng TEDP trong inputs/stations/)
  2. Toạ độ trạm              – bảng co2_ground_stations (+ inputs/station_meta/*.csv bổ sung)
  3. CO2 đo bằng máy cầm tay  – inputs/ground_mobile/*.csv
  4. XCO2 vệ tinh             – inputs/xco2/*.csv (GOSAT, GOSAT-2, OCO-2) và/hoặc Parquet Lake (OCO2, GOSAT2)
Đơn vị CO tại trạm: µg/m³ (như dữ liệu TEDP). CO máy cầm tay: ppm.
"""
import glob
import os
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from .paths import PARQUET_DIR, input_dir, safe_name

POLLUTANTS = ["CO", "NO2", "O3", "SO2"]
CO2_SATURATION_PPM = 2400          # máy cầm tay chạm trần thang đo (2501–2507 ppm lặp lại)
SAT_NAMES = {"OCO2": "OCO-2", "OCO-2": "OCO-2", "GOSAT2": "GOSAT-2", "GOSAT-2": "GOSAT-2", "GOSAT": "GOSAT"}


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
# KẾT NỐI CSDL (đồng bộ, dùng trong tiến trình xử lý)
# ============================================================================
def _engine():
    try:
        from etl.seed_stations import get_sync_engine
        return get_sync_engine()
    except Exception:
        return None


def db_available() -> bool:
    eng = _engine()
    if eng is None:
        return False
    try:
        with eng.connect() as c:
            c.exec_driver_sql("SELECT 1")
        return True
    except Exception:
        return False


# ============================================================================
# 1-2. TRẠM
# ============================================================================
def load_station_meta() -> pd.DataFrame:
    """stationCode, name, lat, lon – từ CSDL, bổ sung/ghi đè bởi file inputs/station_meta/*.csv."""
    frames = []
    eng = _engine()
    if eng is not None:
        try:
            d = pd.read_sql("SELECT station_code, station_name, latitude, longitude FROM co2_ground_stations", eng)
            frames.append(d.rename(columns={"station_code": "stationCode", "station_name": "name",
                                            "latitude": "lat", "longitude": "lon"}))
        except Exception:
            pass
    for p in sorted(glob.glob(os.path.join(input_dir("station_meta"), "*.csv"))):
        d = _read_csv(p)
        lon_col = next((c for c in ("longitude", "longtitude", "lon", "Kinh do") if c in d.columns), None)
        lat_col = next((c for c in ("latitude", "lat", "Vi do") if c in d.columns), None)
        code_col = next((c for c in ("stationCode", "station_code", "code") if c in d.columns), None)
        if not (lon_col and lat_col and code_col):
            continue
        name_col = next((c for c in ("stationName", "station_name", "name") if c in d.columns), code_col)
        frames.append(pd.DataFrame({"stationCode": d[code_col].astype(str), "name": d[name_col],
                                    "lat": pd.to_numeric(d[lat_col], errors="coerce"),
                                    "lon": pd.to_numeric(d[lon_col], errors="coerce")}))
    if not frames:
        return pd.DataFrame(columns=["stationCode", "name", "lat", "lon"])
    m = pd.concat(frames, ignore_index=True).dropna(subset=["lat", "lon"])
    return m.drop_duplicates("stationCode", keep="last").reset_index(drop=True)


def list_station_sources() -> List[Dict[str, Any]]:
    out = [{"id": "db", "label": "CSDL trạm (đã nạp qua Quản lý Trạm mặt đất)", "available": db_available()}]
    for p in sorted(glob.glob(os.path.join(input_dir("stations"), "*.csv"))):
        out.append({"id": "file:" + os.path.basename(p), "label": f"File {os.path.basename(p)}",
                    "available": True, "size_mb": round(os.path.getsize(p) / 1048576, 1)})
    from .paths import JOB_DIR
    for p in sorted(glob.glob(os.path.join(JOB_DIR, "*", "du_lieu_khoi_phuc_TEDP.csv")), reverse=True):
        jid = os.path.basename(os.path.dirname(p))
        out.append({"id": "job:" + jid, "label": f"Dữ liệu đã khôi phục – tác vụ {jid}",
                    "available": True, "size_mb": round(os.path.getsize(p) / 1048576, 1)})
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
        raise ValueError(f"{os.path.basename(path)}: cần cột stationCode và getTime (hoặc station_code, time)")
    out = pd.DataFrame({"stationCode": d[code].astype(str),
                        "time": pd.to_datetime(d[tcol], errors="coerce", utc=True).dt.tz_localize(None)})
    for p in POLLUTANTS:
        src = next((c for c in (p, p.lower()) if c in d.columns), None)
        out[p] = pd.to_numeric(d[src], errors="coerce") if src else np.nan
    out = out.dropna(subset=["time"])
    out.to_parquet(cp, index=False)
    return out


def load_station_hourly(source: str = "db", stations: Optional[List[str]] = None,
                        start: Optional[str] = None, end: Optional[str] = None) -> pd.DataFrame:
    """Bảng dài: stationCode, time (giờ, không múi giờ), CO, NO2, O3, SO2 (µg/m³)."""
    if source == "db":
        eng = _engine()
        if eng is None:
            raise RuntimeError("Không kết nối được CSDL trạm")
        q = "SELECT station_code, time, co, no2, o3, so2 FROM co2_station_measurements WHERE 1=1"
        prm: Dict[str, Any] = {}
        if stations:
            q += " AND station_code = ANY(%(st)s)"
            prm["st"] = list(stations)
        if start:
            q += " AND time >= %(t0)s"
            prm["t0"] = _utc(start)
        if end:
            q += " AND time <= %(t1)s"
            prm["t1"] = _utc(end)
        d = _read_sql_params(eng, q, prm)
        d = d.rename(columns={"station_code": "stationCode", "co": "CO", "no2": "NO2", "o3": "O3", "so2": "SO2"})
        d["time"] = pd.to_datetime(d["time"], utc=True).dt.tz_localize(None)
    elif source.startswith("file:") or source.startswith("job:"):
        if source.startswith("file:"):
            p = os.path.join(input_dir("stations"), safe_name(source[5:]))
        else:   # kết quả của tác vụ khôi phục dữ liệu thiếu
            from .paths import JOB_DIR
            p = os.path.join(JOB_DIR, safe_name(source[4:]), "du_lieu_khoi_phuc_TEDP.csv")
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
    for p in POLLUTANTS:
        if p not in d.columns:
            d[p] = np.nan
    return d[["stationCode", "time"] + POLLUTANTS].reset_index(drop=True)


def _utc(v: str) -> pd.Timestamp:
    t = pd.Timestamp(v)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def _read_sql_params(eng, q: str, prm: Dict[str, Any]) -> pd.DataFrame:
    conn = eng.raw_connection()
    try:
        cur = conn.cursor()
        cur.execute(q, prm)
        cols = [c[0] for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)
    finally:
        conn.close()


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
        inv[f"n_{p}"] = inv["stationCode"].map(d[d[p].notna()].groupby("stationCode")["h"].nunique()).fillna(0).astype(int)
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
            tg = d["Thời gian"].astype(str).str.upper().str.replace("H", ":", regex=False).str.rstrip(":")
            tg = tg.where(tg.str.contains(":"), tg + ":00")
            dt = pd.to_datetime(d["Ngày tháng"].astype(str) + " " + tg, errors="coerce")
        g = pd.DataFrame({
            "STT": d["STT"] if "STT" in d.columns else np.arange(len(d)) + 1,
            "lon": pd.to_numeric(d.get("lon"), errors="coerce"),
            "lat": pd.to_numeric(d.get("lat"), errors="coerce"),
            "CO": pd.to_numeric(d.get("CO"), errors="coerce"),
            "co2": pd.to_numeric(d.get("co2", d.get("CO2")), errors="coerce"),
            "T": pd.to_numeric(d.get("T"), errors="coerce"),
            "RH": pd.to_numeric(d.get("RH"), errors="coerce"),
            "WS": pd.to_numeric(d.get("WS"), errors="coerce"),
            "datetime": dt, "file": os.path.basename(p)})
        if len(files) > 1:
            g["STT"] = g["STT"].astype(str) + f"@{i}"
        frames.append(g)
    gm = pd.concat(frames, ignore_index=True).dropna(subset=["co2", "datetime"])
    gm["saturated"] = gm["co2"] >= CO2_SATURATION_PPM
    if drop_saturated:
        gm = gm[~gm["saturated"]]
    gm["month"] = gm["datetime"].dt.month
    gm["decimal_year"] = gm["datetime"].dt.year + (gm["month"] - 1) / 12.0 + gm["datetime"].dt.day / 365.0
    return gm.reset_index(drop=True)


# ============================================================================
# 4. XCO2 VỆ TINH
# ============================================================================
def xco2_inventory() -> Dict[str, Any]:
    out: Dict[str, Any] = {"csv": [], "parquet": {}}
    for p in sorted(glob.glob(os.path.join(input_dir("xco2"), "*.csv"))):
        try:
            d = _read_csv(p, usecols=lambda c: str(c).strip().lstrip("﻿") in ("source", "time", "year"))
            out["csv"].append({"file": os.path.basename(p), "rows": len(d),
                               "sources": d["source"].value_counts().to_dict() if "source" in d else {}})
        except Exception as e:
            out["csv"].append({"file": os.path.basename(p), "error": str(e)})
    for sat in ("OCO2", "GOSAT2"):
        files = glob.glob(os.path.join(PARQUET_DIR, f"satellite={sat}", "**", "*.parquet"), recursive=True)
        out["parquet"][SAT_NAMES[sat]] = len(files)
    return out


def load_xco2(sources: Optional[List[str]] = None, origin: str = "csv", bbox: Optional[List[float]] = None,
              start: Optional[str] = None, end: Optional[str] = None, good_quality_only: bool = False) -> pd.DataFrame:
    """Trả về source, time, latitude, longitude, xco2, year, month, day (bảng gộp nhiều vệ tinh)."""
    want = {SAT_NAMES.get(s, s) for s in (sources or ["OCO-2", "GOSAT", "GOSAT-2"])}
    frames = []
    if origin in ("csv", "both"):
        for p in sorted(glob.glob(os.path.join(input_dir("xco2"), "*.csv"))):
            d = _read_csv(p)
            if "source" not in d.columns:
                d["source"] = "OCO-2"
            d["source"] = d["source"].astype(str).map(lambda s: SAT_NAMES.get(s.upper().replace(" ", ""), s))
            if good_quality_only and "quality_flag" in d.columns:
                d = d[pd.to_numeric(d["quality_flag"], errors="coerce").fillna(0) == 0]
            frames.append(d[["source", "time", "latitude", "longitude", "xco2"]])
    if origin in ("parquet", "both"):
        import duckdb
        for sat, label in (("OCO2", "OCO-2"), ("GOSAT2", "GOSAT-2")):
            if label not in want:
                continue
            pat = os.path.join(PARQUET_DIR, f"satellite={sat}", "**", "*.parquet")
            if not glob.glob(pat, recursive=True):
                continue
            q = (f"SELECT '{label}' AS source, time, latitude, longitude, xco2 FROM read_parquet(?, hive_partitioning=1, "
                 f"union_by_name=1) WHERE 1=1")
            if good_quality_only:
                q += " AND xco2_quality_flag = 0"
            if bbox:
                q += (f" AND longitude BETWEEN {float(bbox[0])} AND {float(bbox[2])}"
                      f" AND latitude BETWEEN {float(bbox[1])} AND {float(bbox[3])}")
            con = duckdb.connect()
            try:
                frames.append(con.execute(q, [pat]).df())
            finally:
                con.close()
    if not frames:
        raise FileNotFoundError("Chưa có dữ liệu XCO2 (inputs/xco2/*.csv hoặc Parquet Lake)")
    x = pd.concat(frames, ignore_index=True)
    x = x[x["source"].isin(want)].copy()
    t = x["time"]
    if pd.api.types.is_numeric_dtype(t):         # OCO-2 Lite: giây kể từ 1970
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
def list_input_files(kind: str) -> List[Dict[str, Any]]:
    d = input_dir(kind)
    out = []
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        if os.path.isfile(p) and not f.startswith("."):
            out.append({"name": f, "size": os.path.getsize(p),
                        "modified": pd.Timestamp(os.path.getmtime(p), unit="s").isoformat()})
    return out


def qlabel(ts: pd.Series) -> pd.Series:
    return "Q" + ((ts.dt.month - 1) // 3 + 1).astype(str) + "-" + ts.dt.year.astype(str)
