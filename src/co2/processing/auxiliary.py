"""M4.6 Aux Regridder: ERA5 theo giờ (0,25°) → lưới phụ trợ theo ngày (cùng AOI, cùng độ phân giải
với lưới XCO2), ghi ``processed/grid/aux_daily_<res>.zarr``.

Mỗi ngày UTC cho các biến (đơn vị gốc của ERA5):

- ``<v>_mean``: trung bình 24 giờ của ``u10, v10, t2m`` (K), ``blh`` (m), ``sp`` (Pa);
- ``<v>_op``: giá trị tại giờ vệ tinh bay qua (``AuxParams.overpass_hour_utc``): gió, nhiệt độ, lớp
  biên tại lúc đo;
- ``tp_sum``: tổng lượng mưa trong ngày (m; ERA5 cho lượng tích lũy mỗi giờ).

Nội suy tuyến tính đôi (tách theo hai trục); ô lưới đích nằm trong phạm vi lưới ERA5 nên không
ngoại suy.

Cùng quy ước với M4 chính (``pipeline.run``): **worker chỉ tính, driver là nơi duy nhất ghi** Zarr và
``processing_runs`` (``stage='aux'``, khóa ``params_hash`` của ``AuxParams``); lỗi một ngày không
chặn ngày khác; ``run_aux`` bỏ ngày đã xử lý cùng băm (``force=True`` để làm lại).
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import time
import traceback
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from co2 import domain
from co2.processing import gridding
from co2.processing.discover import RawTask, discover
from co2.processing.params import AuxParams
from co2.processing.pipeline import RunSummary
from co2.processing.writer import DEFAULT_LAYOUT, Layout
from co2.storage import zarr_io
from co2.storage.raw_io import RawObjectMissing, download_file
from co2.storage.runs import filter_needing_processing, record_processing_run

log = logging.getLogger(__name__)

STAGE = "aux"
INSTANT = ("u10", "v10", "t2m", "blh", "sp")
ACCUM = ("tp",)
OUT_VARS = (*(f"{v}_mean" for v in INSTANT), *(f"{v}_op" for v in INSTANT), "tp_sum")
EXPECTED_HOURS = 24
_UNITS = {"u10": "m s-1", "v10": "m s-1", "t2m": "K", "blh": "m", "sp": "Pa"}


@dataclass
class AuxSummary(RunSummary):
    """Kết quả ``run_aux`` (cùng các trường với ``RunSummary`` để ``orchestration`` dùng chung)."""

    def format(self) -> str:
        head = (
            f"[m4.6 aux] {self.start} → {self.end}: {self.n_files} tệp ERA5, bỏ qua {self.skipped}, "
            f"OK {self.ok}, lỗi {self.n_errors}, thiếu RAW {self.n_missing}, {self.wall_s:.1f}s "
            f"(tải {self.download_s:.1f}s, đọc+nội suy {self.compute_s:.1f}s, ghi {self.write_s:.1f}s)"
        )
        return "\n".join(
            [
                head,
                *(f"  LỖI {n}: {err}" for n, err in self.errors),
                *(f"  CẢNH BÁO RAW không còn trên S3: {n}" for n in self.missing),
            ]
        )


# ---------------------------------------------------------------- hàm thuần
def interp_matrix(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Ma trận ``(len(dst) × len(src))`` của nội suy tuyến tính 1-D; ``src`` tăng dần."""
    src, dst = np.asarray(src, float), np.asarray(dst, float)
    if dst.min() < src[0] - 1e-9 or dst.max() > src[-1] + 1e-9:
        raise ValueError(
            f"lưới đích [{dst.min()}, {dst.max()}] vượt phạm vi nguồn [{src[0]}, {src[-1]}]"
        )
    i = np.clip(np.searchsorted(src, dst, side="right") - 1, 0, len(src) - 2)
    w = (dst - src[i]) / (src[i + 1] - src[i])
    m = np.zeros((len(dst), len(src)))
    m[np.arange(len(dst)), i] = 1 - w
    m[np.arange(len(dst)), i + 1] = w
    return m


def regrid_day(ds: xr.Dataset, params: AuxParams | None = None) -> dict[str, np.ndarray]:
    """``ds``: ERA5 một ngày UTC (24 giờ). Trả ``{biến: mảng float32 (lat, lon)}`` trên lưới của ``params``."""
    params = params or AuxParams()
    if "expver" in ds.dims:  # lẫn ERA5 và ERA5T
        ds = ds.max("expver", skipna=True)
    tname = "valid_time" if "valid_time" in ds.coords else "time"
    missing = [v for v in (*INSTANT, *ACCUM) if v not in ds.data_vars]
    if missing:
        raise ValueError(f"thiếu biến ERA5: {missing}")
    ds = ds.sortby("latitude").sortby("longitude")
    hours = ds[tname].dt.hour.values
    if hours.size != EXPECTED_HOURS or sorted(hours) != list(range(EXPECTED_HOURS)):
        raise ValueError(f"cần đủ 24 giờ 0..23, có {hours.tolist()}")
    h_op = int(np.flatnonzero(hours == params.overpass_hour_utc)[0])

    lat, lon = gridding.coords(params.grid())
    wlat = interp_matrix(ds["latitude"].values, lat)
    wlon = interp_matrix(ds["longitude"].values, lon)

    def regrid(a2d: np.ndarray) -> np.ndarray:
        if not np.isfinite(a2d).all():
            raise ValueError("ERA5 có giá trị không hữu hạn")
        return (wlat @ a2d.astype(np.float64) @ wlon.T).astype(np.float32)

    out: dict[str, np.ndarray] = {}
    for v in INSTANT:
        a = ds[v].transpose(tname, "latitude", "longitude").values
        out[f"{v}_mean"] = regrid(a.mean(axis=0, dtype=np.float64))
        out[f"{v}_op"] = regrid(a[h_op])
    tp = ds["tp"].transpose(tname, "latitude", "longitude").values
    out["tp_sum"] = regrid(tp.sum(axis=0, dtype=np.float64))
    return out


def _var_attrs(params: AuxParams) -> dict[str, dict]:
    attrs: dict[str, dict] = {}
    for v in INSTANT:
        attrs[f"{v}_mean"] = {"units": _UNITS[v], "long_name": f"ERA5 {v}, daily mean (24 h UTC)"}
        attrs[f"{v}_op"] = {
            "units": _UNITS[v],
            "long_name": f"ERA5 {v} at {params.overpass_hour_utc:02d}:00 UTC (satellite overpass)",
        }
    attrs["tp_sum"] = {"units": "m", "long_name": "ERA5 total precipitation, daily sum"}
    return attrs


# ---------------------------------------------------------------- ghi (chỉ driver)
def init_aux_store(
    params: AuxParams, *, version: str | None = None, layout: Layout = DEFAULT_LAYOUT
) -> str:
    """Tạo (nếu chưa có) Zarr lưới phụ trợ theo ngày; đã có thì kiểm tra khớp lưới. Trả đường dẫn."""
    path = layout.grid_aux_zarr(params.res_deg)
    lat, lon = gridding.coords(params.grid())
    zarr_io.create_grid_store(
        path,
        time=pd.date_range(domain.TIME_START, domain.TIME_END, freq="D"),
        lat=lat,
        lon=lon,
        variables={v: np.float32 for v in OUT_VARS},
        attrs={
            "source": domain.ERA5_SOURCE,
            "product_version": version or domain.ERA5_VERSION,
            "aoi_west_south_east_north": list(params.aoi),
            "resolution_deg": params.res_deg,
            "overpass_hour_utc": params.overpass_hour_utc,
            "aux_version": params.version,
            "regrid_method": "bilinear (separable), 0.25 deg -> grid of resolution_deg",
        },
        var_attrs=_var_attrs(params),
    )
    return path


def write_aux_day(
    params: AuxParams, day: date, grids: dict[str, np.ndarray], *, layout: Layout = DEFAULT_LAYOUT
) -> None:
    """Ghi (hoặc ghi đè) đúng một ngày của Zarr phụ trợ."""
    zarr_io.write_grid_day(layout.grid_aux_zarr(params.res_deg), day, grids)


# ---------------------------------------------------------------- worker
def process_aux_file(
    task: RawTask, params: AuxParams, tmp_root: str | None = None, fs=None
) -> dict:
    """Xử lý một tệp ERA5 (chạy trên worker): tải RAW, nội suy. **Không ghi gì**, không ném lỗi."""
    t0 = time.perf_counter()
    res: dict = {"status": "OK", "raw_file_id": task.raw_file_id, "file_name": task.file_name}
    workdir = Path(tempfile.mkdtemp(prefix="co2_aux_", dir=tmp_root))
    try:
        local = workdir / task.file_name
        download_file(task.object_key, local, expected_checksum=task.checksum, fs=fs)
        t1 = time.perf_counter()
        with xr.open_dataset(local, engine="h5netcdf") as ds:
            n_times = int(ds["valid_time" if "valid_time" in ds.coords else "time"].size)
            grids = regrid_day(ds.load(), params)
        res.update(
            n_total=n_times,
            n_cells=int(next(iter(grids.values())).size),
            grids=grids,
            download_s=round(t1 - t0, 4),
            compute_s=round(time.perf_counter() - t1, 4),
        )
    except RawObjectMissing as e:  # danh mục còn nhưng object đã mất: cảnh báo, không phải lỗi
        res.update(status="MISSING", error=f"RAW không còn trên S3: {e}")
    except Exception as e:  # noqa: BLE001 - cách ly lỗi: không chặn các ngày khác
        res.update(
            status="ERROR", error=f"{type(e).__name__}: {e}", trace=traceback.format_exc(limit=4)
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    res["elapsed_s"] = round(time.perf_counter() - t0, 4)
    return res


# ---------------------------------------------------------------- driver
def _results(todo, params, client, tmp_root, fs):
    tmp = None if tmp_root is None else str(tmp_root)
    if client is None:
        for t in todo:
            yield t, process_aux_file(t, params, tmp, fs)
        return

    from dask.distributed import as_completed

    futures = client.map(process_aux_file, todo, params=params, tmp_root=tmp, pure=False)
    by_future = dict(zip(futures, todo, strict=True))
    for fut in as_completed(futures):
        t = by_future[fut]
        try:
            yield t, fut.result()
        except Exception as e:  # noqa: BLE001 - vd KilledWorker: chỉ ngày đó lỗi
            yield t, {"status": "ERROR", "error": f"{type(e).__name__}: {e}", "elapsed_s": None}


def run_aux(
    start: date,
    end: date,
    params: AuxParams | None = None,
    *,
    client=None,
    force: bool = False,
    record_runs: bool = True,
    version: str | None = None,
    layout: Layout = DEFAULT_LAYOUT,
    tmp_root: str | Path | None = None,
    engine=None,
    fs=None,
) -> AuxSummary:
    """ERA5 (``raw_files``, ``source='era5'``) trong ``[start, end]`` → lưới phụ trợ theo ngày.

    Giống ``pipeline.run``: bỏ ngày đã có dòng ``OK`` cùng băm (``force`` để làm lại); lỗi một ngày
    được ghi ``ERROR`` rồi chạy tiếp. ``client=None`` chạy tuần tự; truyền ``Client`` để song song.
    """
    params = params or AuxParams()
    phash = params.hash()
    summary = AuxSummary(start, end, phash)

    tasks = discover(start, end, source=domain.ERA5_SOURCE, version=version, engine=engine)
    summary.n_files = len(tasks)
    needed = set(
        filter_needing_processing(
            [t.raw_file_id for t in tasks],
            stage=STAGE,
            params_hash=phash,
            force=force,
            engine=engine,
        )
    )
    todo = [t for t in tasks if t.raw_file_id in needed]
    summary.skipped = len(tasks) - len(todo)
    log.info(
        "%d ngày ERA5, bỏ qua %d (đã xử lý cùng tham số), xử lý %d",
        len(tasks),
        summary.skipped,
        len(todo),
    )
    if not todo:
        return summary

    init_aux_store(params, layout=layout)
    t0 = time.perf_counter()
    for task, res in _results(todo, params, client, tmp_root, fs):
        t_w = time.perf_counter()
        _handle(task, res, params, summary, record_runs, layout, engine)
        summary.write_s += time.perf_counter() - t_w
    summary.wall_s = round(time.perf_counter() - t0, 3)
    summary.write_s = round(summary.write_s, 3)
    for k in ("download_s", "compute_s"):
        setattr(summary, k, round(getattr(summary, k), 3))
    return summary


def _handle(task, res, params, summary, record_runs, layout, engine) -> None:
    """Ghi kết quả một ngày (driver) và ``processing_runs``. Không ném lỗi của tệp."""
    status, error = res["status"], res.get("error") or "lỗi không rõ"
    if status == "OK":
        try:
            write_aux_day(params, task.day, res["grids"], layout=layout)
        except Exception as e:  # noqa: BLE001 - lỗi ghi của một ngày: ghi ERROR, chạy tiếp
            status, error = "ERROR", f"ghi kết quả lỗi: {type(e).__name__}: {e}"
            log.error("%s: %s", task.file_name, error)
    for k in ("download_s", "compute_s"):
        setattr(summary, k, getattr(summary, k) + (res.get(k) or 0.0))
    if status == "OK":
        summary.ok += 1
        summary.ok_days.append(task.day)
        log.info("OK  %s (%.2fs)", task.day, res["elapsed_s"])
    elif status == "MISSING":  # xem pipeline._handle: không ghi processing_runs, chỉ cảnh báo
        summary.missing.append(task.file_name)
        log.warning("RAW không còn trên S3, bỏ qua %s %s: %s", task.day, task.file_name, error)
        return
    else:
        summary.errors.append((task.file_name, error))
        log.error("ERR %s %s: %s", task.day, task.file_name, error)
    if not record_runs:
        return
    record_processing_run(
        raw_file_id=task.raw_file_id,
        stage=STAGE,
        params_hash=summary.params_hash,
        status=status,
        error=error if status == "ERROR" else None,
        n_total=res.get("n_total"),
        n_cells=res.get("n_cells"),
        elapsed_s=res.get("elapsed_s"),
        engine=engine,
    )


__all__ = [
    "OUT_VARS",
    "STAGE",
    "AuxSummary",
    "init_aux_store",
    "interp_matrix",
    "process_aux_file",
    "regrid_day",
    "run_aux",
    "write_aux_day",
]
