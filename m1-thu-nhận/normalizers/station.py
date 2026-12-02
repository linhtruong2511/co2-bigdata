"""M1.4 Station Normalizer: CSV trạm thô (vùng RAW) -> bản ghi chuẩn.

Đọc từng tệp raw <mã trạm>_YYYYMMDD.csv (dạng rộng, giờ địa phương, tên cột tiếng Việt) và tạo
bản ghi dạng dài theo bảng obs.measurements của tài liệu thiết kế:
    time (UTC) | station_id | parameter | value | unit | qc_flag (0 hợp lệ, 1 nghi ngờ, 2 loại)
Giá trị sai đơn vị hoặc ngoài khoảng vẫn được lưu nhưng gắn qc_flag; ô thiếu thì không sinh bản ghi.
Dữ liệu raw không bị sửa: đổi quy tắc chỉ cần chuẩn hóa lại.

Đầu ra (thay cho PostgreSQL ở giai đoạn này), dưới OBS_DIR:
    measurements/<station_id>/<YYYY-MM>.parquet   (tháng theo UTC; upsert theo (time, parameter))
    stations.parquet                              (từ danh mục trạm: tọa độ, trạng thái...)
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import config as cfg

MEASUREMENT_COLUMNS = ["time", "station_id", "parameter", "value", "unit", "qc_flag"]


def norm_version() -> str:
    """Băm của mọi tham số ảnh hưởng đến kết quả; đổi tham số thì tệp được chuẩn hóa lại."""
    payload = json.dumps(
        [cfg.NORMALIZER_VERSION, cfg.STATION_TZ, cfg.STATION_PARAMS, cfg.STATION_QC,
         cfg.STATION_MET_GROUP, sorted(map(str, cfg.STATION_UNIT_OVERRIDES.items()))],
        sort_keys=True, default=str, ensure_ascii=True)
    return hashlib.sha1(payload.encode()).hexdigest()[:12]


# ---------------------------------------------------------------- QC
def apply_qc(m: pd.DataFrame) -> pd.DataFrame:
    """Gắn qc_flag theo STATION_QC và quy tắc nhóm khí tượng. m chỉ chứa một trạm."""
    if m.empty:
        return m.assign(qc_flag=np.empty(0, np.int8))
    par = m["parameter"]
    ok_lo = par.map({p: v[1][0] for p, v in cfg.STATION_QC.items()}).to_numpy(float)
    ok_hi = par.map({p: v[1][1] for p, v in cfg.STATION_QC.items()}).to_numpy(float)
    ab_lo = par.map({p: v[2][0] for p, v in cfg.STATION_QC.items()}).to_numpy(float)
    ab_hi = par.map({p: v[2][1] for p, v in cfg.STATION_QC.items()}).to_numpy(float)
    v = m["value"].to_numpy(float)
    flag = np.zeros(len(m), np.int8)
    flag[(v < ok_lo) | (v > ok_hi)] = 1
    flag[(v < ab_lo) | (v > ab_hi)] = 2

    bad_t = m.loc[(par == "pressure") & (flag == 2), "time"]
    if len(bad_t):
        grp = par.isin(cfg.STATION_MET_GROUP).to_numpy() & m["time"].isin(bad_t).to_numpy()
        flag[grp] = np.maximum(flag[grp], 1)
    return m.assign(qc_flag=flag)


# ---------------------------------------------------------------- chuẩn hóa một tệp
def normalize_file(path: Path) -> tuple[pd.DataFrame, dict]:
    station_id = path.stem.rpartition("_")[0].strip()
    df = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    local = pd.to_datetime(df["getTime"], format=cfg.STATION_TIME_FORMAT)
    t = local.dt.tz_localize(cfg.STATION_TZ).dt.tz_convert("UTC")

    frames, seen, n_nonnumeric = [], set(), 0
    for col in df.columns:
        p = cfg.STATION_PARAMS.get(col)
        if p is None or p in seen:          # cột lạ hoặc cột trùng chỉ tiêu (Độ ẩm / RH): bỏ
            continue
        seen.add(p)
        raw = df[col].str.strip()
        present = ~raw.str.lower().isin(cfg.STATION_MISSING_TOKENS)
        val = pd.to_numeric(raw.where(present), errors="coerce")
        n_nonnumeric += int((present & val.isna()).sum())
        keep = val.notna()
        factor = float(cfg.STATION_UNIT_OVERRIDES.get((station_id, p), 1.0))
        frames.append(pd.DataFrame({
            "time": t[keep], "station_id": station_id, "parameter": p,
            "value": val[keep] * factor, "unit": cfg.STATION_QC[p][0]}))
    m = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=MEASUREMENT_COLUMNS[:-1])
    n_before = len(m)
    m = m.drop_duplicates(["time", "parameter"], keep="last")   # loại bản ghi trùng
    m = apply_qc(m)[MEASUREMENT_COLUMNS]
    stats = {"n_rows": int(len(m)), "n_flag1": int((m["qc_flag"] == 1).sum()),
             "n_flag2": int((m["qc_flag"] == 2).sum()), "n_dup_dropped": n_before - len(m),
             "n_non_numeric_dropped": n_nonnumeric}
    return m, stats


# ---------------------------------------------------------------- ghi (upsert theo tháng UTC)
def measurement_path(obs_dir: Path, station_id: str, month: str) -> Path:
    return obs_dir / "measurements" / station_id / f"{month}.parquet"


def upsert_measurements(m: pd.DataFrame, obs_dir: Path) -> int:
    """Ghi theo (trạm, tháng UTC); khóa (time, parameter) nên chạy lại không sinh bản ghi trùng."""
    if m.empty:
        return 0
    month = m["time"].dt.strftime("%Y-%m")
    n_files = 0
    for (sid, mon), g in m.groupby([m["station_id"], month]):
        path = measurement_path(obs_dir, sid, mon)
        if path.exists():
            g = pd.concat([pd.read_parquet(path), g], ignore_index=True)
        g = (g.drop_duplicates(["time", "parameter"], keep="last")
              .sort_values(["time", "parameter"]).reset_index(drop=True))
        g["qc_flag"] = g["qc_flag"].astype("int8")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".parquet.part")
        g.to_parquet(tmp, index=False, compression="zstd")
        os.replace(tmp, path)
        n_files += 1
    return n_files


# ---------------------------------------------------------------- chạy cho một khoảng ngày
def _day_of(name: str) -> date:
    return datetime.strptime(name.rsplit("_", 1)[1][:8], "%Y%m%d").date()


def run(manifest: dict, source: str, version: str, start: date, end: date, raw_dir: Path,
        obs_dir: Path, force: bool = False, verbose: bool = True) -> dict:
    """Chuẩn hóa các tệp REGISTERED trong [start, end] chưa chuẩn hóa với tham số hiện tại.
    Cập nhật manifest tại chỗ (người gọi lưu manifest)."""
    nv = norm_version()
    prefix = f"{source}/{version}/"
    todo, skipped = [], 0
    for key, rec in sorted(manifest.items()):
        if not key.startswith(prefix) or rec.get("status") != "REGISTERED":
            continue
        day = _day_of(rec["file_name"])
        if not (start <= day <= end):
            continue
        if not force and rec.get("normalized", {}).get("version") == nv:
            skipped += 1
            continue
        todo.append((key, day))
    if verbose:
        print(f"[normalize] {len(todo)} tep can chuan hoa, bo qua {skipped} (da chuan hoa, norm_version={nv})")

    frames, per_station, errors, done = [], {}, [], []
    for key, day in todo:
        rec = manifest[key]
        path = raw_dir / source / version / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}" / rec["file_name"]
        try:
            m, st = normalize_file(path)
        except Exception as e:
            errors.append((key, f"{type(e).__name__}: {e}"))
            continue
        frames.append(m)
        done.append((key, st))
        agg = per_station.setdefault(path.stem.rpartition("_")[0],
                                     {"files": 0, "n_rows": 0, "n_flag1": 0, "n_flag2": 0})
        agg["files"] += 1
        for k in ("n_rows", "n_flag1", "n_flag2"):
            agg[k] += st[k]

    all_m = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=MEASUREMENT_COLUMNS)
    n_parts = upsert_measurements(all_m, obs_dir)
    now = datetime.now(timezone.utc).isoformat()
    for key, st in done:                    # chỉ đánh dấu sau khi đã ghi xong (chạy lại an toàn)
        manifest[key]["normalized"] = {"version": nv, "at": now, "rows": st["n_rows"],
                                       "flag1": st["n_flag1"], "flag2": st["n_flag2"],
                                       "dup_dropped": st["n_dup_dropped"],
                                       "non_numeric_dropped": st["n_non_numeric_dropped"]}
    if verbose:
        for sid, a in sorted(per_station.items()):
            print(f"  {sid:<18} files={a['files']:>4} rows={a['n_rows']:>7} "
                  f"flag1={a['n_flag1']:>5} flag2={a['n_flag2']:>5}")
        for key, err in errors:
            print(f"  LOI {key}: {err}")
        print(f"[normalize] ghi {len(all_m)} ban ghi vao {n_parts} phan vung -> {obs_dir / 'measurements'}")
    return {"files": len(done), "skipped": skipped, "errors": errors, "rows": int(len(all_m)),
            "partitions": n_parts, "per_station": per_station}


# ---------------------------------------------------------------- danh mục trạm -> obs.stations
def latest_catalog(raw_dir: Path, source: str = "station") -> Path | None:
    files = sorted((raw_dir / source / "catalog").glob("*.csv"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def build_stations(catalog: Path) -> pd.DataFrame:
    c = pd.read_csv(catalog, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    lon_col = "longitude" if "longitude" in c.columns else "longtitude"   # nguồn viết sai chính tả
    lat = pd.to_numeric(c["latitude"], errors="coerce")
    lon = pd.to_numeric(c[lon_col], errors="coerce")
    la0, la1, lo0, lo1 = cfg.STATION_VN_BOUNDS
    in_vn = lat.between(la0, la1) & lon.between(lo0, lo1)
    geom = pd.Series([f"POINT({x} {y})" if ok else None for x, y, ok in zip(lon, lat, in_vn)])
    name = c["stationName"].str.strip()
    out = pd.DataFrame({
        "station_id": c["stationCode"].str.strip(),
        "name": name,
        "province": name.str.split(":", n=1).str[0].str.strip().where(name.str.contains(":"), None),
        "station_type": name.str.extract(r"\((KK|LCS)\)\s*$")[0],
        "address": c["address"].str.strip().replace("", None),
        "provider": None,                                   # nguồn không cung cấp
        "latitude": lat.where(in_vn), "longitude": lon.where(in_vn),
        "geom_wkt": geom,
        "coord_status": np.select([lat.isna() | lon.isna(), ~in_vn], ["missing", "out_of_bounds"], "ok"),
        "active": c["status"].str.strip() == cfg.STATION_ACTIVE_STATUS,
        "status_raw": c["status"].str.strip(),
        "created_at": c["createdAt"].str.strip().replace("", None),
    })
    dup = out["station_id"].duplicated(keep="last")
    return out[~dup].sort_values("station_id").reset_index(drop=True)


def write_stations(catalog: Path, obs_dir: Path) -> pd.DataFrame:
    st = build_stations(catalog)
    obs_dir.mkdir(parents=True, exist_ok=True)
    path = obs_dir / "stations.parquet"
    tmp = path.with_suffix(".parquet.part")
    st.to_parquet(tmp, index=False)
    os.replace(tmp, path)
    return st
