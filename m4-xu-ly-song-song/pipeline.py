"""Điều phối M4: một tệp RAW = một task (đọc -> cắt AOI -> QC -> gộp lưới -> ghi parquet),
driver ghi Zarr theo vùng ngày và cập nhật nhật ký xử lý.

Các hàm ở đây không phụ thuộc Airflow nên sau này dag_process_xco2 chỉ cần gọi `run()`.
"""
from __future__ import annotations

import json
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

import config
import gridding
import writer
from io_lite import read_lite
from qc import apply_qc


# ---------- khám phá tệp (đọc catalog của M1 ở dạng manifest) ----------
def discover(source: str, start: date, end: date, manifest_path: Path | None = None,
             raw_dir: Path | None = None) -> tuple[list[dict], str]:
    m1 = config.load_m1_config()
    cfg = m1.SOURCES[source]
    version = cfg["version"]
    raw_dir = raw_dir or config.M1_RAW_DIR
    manifest_path = manifest_path or config.M1_MANIFEST
    manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_path.exists() else {}

    tasks = []
    base = raw_dir / source / str(version)
    for path in sorted([*base.glob("*/*/*/*.nc4"), *base.glob("*/*/*/*.nc")]):
        key = f"{source}/{version}/{path.name}"
        if manifest.get(key, {}).get("status") != "REGISTERED":
            continue
        y, mth, d = (int(x) for x in path.parts[-4:-1])
        day = date(y, mth, d)
        if start <= day <= end:
            tasks.append({"key": key, "path": str(path), "day": day.isoformat(),
                          "n_aoi_good_m1": manifest[key].get("n_aoi_good")})
    return tasks, version


# ---------- xử lý một tệp (chạy trên worker) ----------
def process_file(task: dict, p: config.Params, out_root: str, source: str, version: str,
                 var_map: dict, write_parquet: bool = True) -> dict:
    t0 = time.perf_counter()
    res = {"key": task["key"], "day": task["day"], "status": "OK"}
    try:
        day = date.fromisoformat(task["day"])
        df, n_total = read_lite(Path(task["path"]), var_map, p.aoi)
        n_aoi = len(df)
        df = apply_qc(df, p)
        grids = gridding.grid_day(df, p)
        if write_parquet:
            writer.write_soundings(df, Path(out_root), source, version, day, p)
        res.update(n_total=n_total, n_aoi=n_aoi, n_qc=len(df),
                   n_cells=int((grids["n_obs"] > 0).sum()), grids=grids)
    except Exception as e:  # cách ly lỗi: không chặn các tệp khác
        res.update(status="ERROR", error=f"{type(e).__name__}: {e}",
                   trace=traceback.format_exc(limit=3))
    res["elapsed_s"] = round(time.perf_counter() - t0, 3)
    return res


# ---------- nhật ký xử lý ----------
def _log_path(out_root: Path) -> Path:
    return out_root / "processed" / "processing_log.json"


def load_log(out_root: Path) -> dict:
    p = _log_path(out_root)
    return json.loads(p.read_text("utf-8")) if p.exists() else {}


def save_log(out_root: Path, log: dict) -> None:
    p = _log_path(out_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(log, indent=2, ensure_ascii=False), "utf-8")


# ---------- điều phối ----------
def run(source: str, start: date, end: date, p: config.Params | None = None,
        out_root: Path | None = None, client=None, force: bool = False,
        write_parquet: bool = True, manifest_path: Path | None = None,
        raw_dir: Path | None = None, verbose: bool = True) -> dict:
    """client=None: chạy tuần tự trong tiến trình hiện tại (dùng cho kiểm thử, gỡ lỗi)."""
    p = p or config.Params()
    out_root = Path(out_root or config.DATA_DIR)
    tasks, version = discover(source, start, end, manifest_path, raw_dir)
    var_map = config.load_m1_config().SOURCES[source]["var_map"]

    log = load_log(out_root)
    phash = p.hash()
    store = writer.init_grid_store(out_root, p, source, version)

    todo = [t for t in tasks
            if force or not (log.get(t["key"], {}).get("status") == "OK"
                             and log[t["key"]].get("params_hash") == phash)]
    skipped = len(tasks) - len(todo)
    if verbose:
        print(f"[m4] {len(tasks)} tệp trong khoảng; bỏ qua {skipped} (đã xử lý cùng tham số); "
              f"xử lý {len(todo)}")

    t0 = time.perf_counter()
    args = (p, str(out_root), source, version, var_map, write_parquet)
    if client is None:
        results = (process_file(t, *args) for t in todo)
    else:
        from dask.distributed import as_completed
        futs = client.map(process_file, todo, *[[a] * len(todo) for a in args], pure=False)
        results = (f.result() for f in as_completed(futs))

    n_ok = n_err = 0
    errors = []
    try:
        for r in results:
            if r["status"] == "OK":
                writer.write_grid_day(store, date.fromisoformat(r["day"]), r.pop("grids"))
                n_ok += 1
                if verbose:
                    print(f"  OK  {r['day']} aoi={r['n_aoi']} qc={r['n_qc']} "
                          f"cells={r['n_cells']} ({r['elapsed_s']}s)")
            else:
                n_err += 1
                errors.append(r)
                if verbose:
                    print(f"  ERR {r['day']} {r['key']}: {r['error']}")
            log[r["key"]] = {k: v for k, v in r.items() if k not in ("grids", "trace", "key")}
            log[r["key"]].update(params_hash=phash,
                                 processed_at=datetime.now(timezone.utc).isoformat())
    finally:
        save_log(out_root, log)

    wall = round(time.perf_counter() - t0, 3)
    summary = {"n_files": len(tasks), "skipped": skipped, "ok": n_ok, "errors": n_err,
               "wall_s": wall, "store": str(store), "error_details": errors}
    if verbose:
        print(f"[m4] xong: ok={n_ok} lỗi={n_err} thời gian={wall}s -> {store}")
    return summary


# ---------- M4.6: dữ liệu phụ trợ ERA5 -> lưới ----------
def process_aux_file(task: dict, p: config.Params, aux: config.AuxParams) -> dict:
    """Worker: một tệp ERA5 (một ngày UTC) -> các lưới phụ trợ của ngày đó."""
    import xarray as xr

    import aux_regrid
    t0 = time.perf_counter()
    res = {"key": task["key"], "day": task["day"], "status": "OK"}
    try:
        with xr.open_dataset(task["path"], engine="h5netcdf") as ds:
            res["grids"] = aux_regrid.regrid_day(ds.load(), p, aux)
        res["n_vars"] = len(res["grids"])
    except Exception as e:
        res.update(status="ERROR", error=f"{type(e).__name__}: {e}", trace=traceback.format_exc(limit=3))
    res["elapsed_s"] = round(time.perf_counter() - t0, 3)
    return res


def run_aux(start: date, end: date, p: config.Params | None = None,
            aux: config.AuxParams | None = None, out_root: Path | None = None, client=None,
            force: bool = False, manifest_path: Path | None = None, raw_dir: Path | None = None,
            verbose: bool = True) -> dict:
    """M4.6: ERA5 (từ M1) -> data/processed/grid/aux_daily_<res>deg.zarr. Idempotent theo (tệp, tham số)."""
    p = p or config.Params()
    aux = aux or config.AuxParams()
    out_root = Path(out_root or config.DATA_DIR)
    tasks, version = discover(config.ERA5_SOURCE, start, end, manifest_path, raw_dir)
    log, ahash = load_log(out_root), aux.hash(p)
    store = writer.init_aux_store(out_root, p, version, aux.overpass_hour_utc)

    todo = [t for t in tasks
            if force or not (log.get(t["key"], {}).get("status") == "OK"
                             and log[t["key"]].get("params_hash") == ahash)]
    skipped = len(tasks) - len(todo)
    if verbose:
        print(f"[m4.6] {len(tasks)} tệp ERA5 trong khoảng; bỏ qua {skipped}; xử lý {len(todo)}")

    t0 = time.perf_counter()
    if client is None:
        results = (process_aux_file(t, p, aux) for t in todo)
    else:
        from dask.distributed import as_completed
        futs = client.map(process_aux_file, todo, [p] * len(todo), [aux] * len(todo), pure=False)
        results = (f.result() for f in as_completed(futs))

    n_ok = n_err = 0
    errors = []
    try:
        for r in results:
            if r["status"] == "OK":
                writer.write_grid_day(store, date.fromisoformat(r["day"]), r.pop("grids"))
                n_ok += 1
                if verbose:
                    print(f"  OK  {r['day']} ({r['elapsed_s']}s)")
            else:
                n_err += 1
                errors.append(r)
                if verbose:
                    print(f"  ERR {r['day']} {r['key']}: {r['error']}")
            log[r["key"]] = {k: v for k, v in r.items() if k not in ("grids", "trace", "key")}
            log[r["key"]].update(params_hash=ahash, processed_at=datetime.now(timezone.utc).isoformat())
    finally:
        save_log(out_root, log)
    wall = round(time.perf_counter() - t0, 3)
    if verbose:
        print(f"[m4.6] xong: ok={n_ok} lỗi={n_err} thời gian={wall}s -> {store}")
    return {"n_files": len(tasks), "skipped": skipped, "ok": n_ok, "errors": n_err, "wall_s": wall,
            "store": str(store), "error_details": errors}


# ---------- M4.7: bảng ghép sounding + trạm + phụ trợ ----------
def colloc_path(out_root: Path, source: str, day: date) -> Path:
    return (out_root / "processed" / "training" / f"collocated_v1_{source}"
            / f"year={day:%Y}" / f"month={day:%m}" / f"part-{day:%Y%m%d}.parquet")


def _read_soundings(out_root: Path, source: str, day: date):
    import geopandas as gpd
    path = writer.sounding_path(out_root, source, day)
    if not path.exists():
        return None
    g = gpd.read_parquet(path)
    df = g.drop(columns="geometry")
    df["lon"], df["lat"] = g.geometry.x.to_numpy(), g.geometry.y.to_numpy()
    return df


def run_collocate(source: str, start: date, end: date, p: config.Params | None = None,
                  cp: config.CollocParams | None = None, out_root: Path | None = None,
                  obs_dir: Path | None = None, verbose: bool = True) -> dict:
    """Ghép sounding đã xử lý (M4) với lưới phụ trợ (M4.6) và dữ liệu trạm chuẩn hóa (M1.4).

    Luôn tính lại và ghi đè từng ngày (rẻ, idempotent): một tệp mỗi ngày có sounding.
    """
    import duckdb
    import pyarrow as pa
    import pyarrow.parquet as pq
    import xarray as xr

    import collocation

    p = p or config.Params()
    cp = cp or config.CollocParams()
    out_root = Path(out_root or config.DATA_DIR)
    obs_dir = Path(obs_dir or config.M1_OBS_DIR)

    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    snd = {d: _read_soundings(out_root, source, d) for d in days}
    present = [d for d in days if snd[d] is not None and len(snd[d])]
    for d in days:
        if d not in present:
            colloc_path(out_root, source, d).unlink(missing_ok=True)   # tránh tệp cũ sót lại
    if verbose:
        print(f"[m4.7] {len(present)}/{len(days)} ngày có sounding trong {source}; "
              f"R={cp.radius_km:g} km, ±{cp.window_hours} h")

    stations = pd.read_parquet(obs_dir / "stations.parquet", columns=["station_id", "latitude", "longitude"])
    lo = pd.Timestamp(start, tz="UTC") - pd.Timedelta(hours=cp.window_hours + 24)
    hi = pd.Timestamp(end, tz="UTC") + pd.Timedelta(hours=cp.window_hours + 48)
    pl = ",".join(f"'{c}'" for c in config.STATION_FEATURE_PARAMS)
    glob = (obs_dir / "measurements" / "*" / "*.parquet").as_posix()
    meas = duckdb.sql(
        f"select station_id, time, parameter, value from read_parquet('{glob}') "
        f"where qc_flag = 0 and parameter in ({pl}) "
        f"and time >= TIMESTAMPTZ '{lo:%Y-%m-%d %H:%M:%S}+00' and time < TIMESTAMPTZ '{hi:%Y-%m-%d %H:%M:%S}+00'"
    ).df()
    feats = collocation.station_window_features(meas, cp.window_hours)

    aux = None
    apath = writer.aux_store(out_root, p)
    if apath.exists():
        aux = xr.open_zarr(apath, consolidated=False).sel(time=slice(str(start), str(end))).load()
    elif verbose:
        print("[m4.7] cảnh báo: chưa có lưới phụ trợ (chạy M4.6 trước); các cột ERA5 sẽ trống")

    meta = {"source": source, "radius_km": cp.radius_km, "window_hours": cp.window_hours,
            "params_hash": cp.hash(), "grid_hash": p.hash(),
            "station_params": list(config.STATION_FEATURE_PARAMS),
            "created_at": datetime.now(timezone.utc).isoformat()}
    summary = {"days": len(present), "soundings": 0, "matched": 0, "has_station": 0, "with_aux": 0,
               "stations": set(), "dist_km": []}
    for d in present:
        out = collocation.collocate(snd[d], stations, feats, aux, p, cp)
        path = colloc_path(out_root, source, d)
        path.parent.mkdir(parents=True, exist_ok=True)
        table = pa.Table.from_pandas(out, preserve_index=False)
        table = table.replace_schema_metadata({**(table.schema.metadata or {}),
                                               b"co2_m4_colloc": json.dumps(meta).encode()})
        tmp = path.with_suffix(".parquet.part")
        pq.write_table(table, tmp, compression="zstd")
        tmp.replace(path)
        m = out["station_id"].notna()
        summary["soundings"] += len(out)
        summary["matched"] += int(m.sum())
        summary["has_station"] += int(out["has_station"].sum())
        summary["with_aux"] += int(out["t2m_mean"].notna().sum())
        summary["stations"] |= set(out.loc[m, "station_id"])
        summary["dist_km"] += out.loc[m, "station_dist_km"].tolist()
        if verbose and (m.any() or len(present) <= 5):
            print(f"  {d} soundings={len(out)} gan tram={int(m.sum())} co du lieu tram={int(out['has_station'].sum())}")
    summary["stations"] = sorted(summary["stations"])
    if verbose:
        dk = summary["dist_km"]
        print(f"[m4.7] xong: {summary['soundings']} sounding, trong R={summary['matched']}, "
              f"có dữ liệu trạm={summary['has_station']}, có phụ trợ={summary['with_aux']}"
              + (f", khoảng cách {min(dk):.0f}–{max(dk):.0f} km" if dk else ""))
    return summary
