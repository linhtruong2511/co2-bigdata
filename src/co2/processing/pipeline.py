"""Điều phối M4: một tệp RAW = một task; **driver là nơi duy nhất ghi** Zarr, Parquet và
``processing_runs``. Không phụ thuộc Airflow: ``dag_process_xco2`` chỉ cần gọi ``run()``.

Luồng của ``run()``:

1. ``discover``: tệp ``REGISTERED`` trong khoảng ngày (từ ``raw_files``).
2. Bỏ tệp đã có dòng ``OK`` cùng ``params_hash`` ở ``processing_runs`` (``force=True`` để làm lại).
3. Mỗi tệp còn lại chạy ``process_raw_file`` (trên worker Dask, hoặc tuần tự nếu ``client=None``):
   tải RAW về thư mục tạm → cắt AOI → QC → gộp lưới. Worker **chỉ trả dữ liệu về**, không ghi gì.
4. Driver nhận từng kết quả: ghi lưới ngày (Zarr) và sounding (Parquet, mỗi ngày một tệp), rồi ghi
   ``processing_runs`` (``OK`` chỉ sau khi ghi xong cả hai).

Tệp RAW có trong danh mục nhưng đã bị xóa khỏi S3 (``RawObjectMissing``) **không phải lỗi**: chỉ cảnh
báo (``RunSummary.missing``), không ghi ``processing_runs`` và không làm run failed; mỗi lần chạy sau
vẫn cảnh báo lại cho đến khi tệp được tải lại hoặc dòng ``raw_files`` được dọn.

Cách ly lỗi: tệp lỗi (hỏng, thiếu biến, checksum lệch, worker chết, lỗi ghi) được ghi ``ERROR`` rồi
chạy tiếp; lần chạy sau tự thử lại đúng các tệp đó. Chống ghi đè đồng thời: chỉ driver ghi. Mỗi ngày
là một tệp Parquet và một chunk Zarr riêng nên hai lần ``run()`` khác ngày không đụng nhau; cùng
ngày thì ghi đè nhau (kết quả y hệt nếu cùng tham số, nhưng ``processing_runs`` có thể ghi trùng),
nên DAG vẫn nên đặt ``max_active_runs=1``.
"""

from __future__ import annotations

import logging
import time
import traceback
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from co2 import domain
from co2.processing import gridding
from co2.processing.discover import RawTask, discover
from co2.processing.params import Params
from co2.processing.qc import apply_qc
from co2.processing.reader import read_raw
from co2.processing.writer import (
    DEFAULT_LAYOUT,
    Layout,
    init_grid_store,
    write_grid_day,
    write_soundings_day,
)
from co2.storage.raw_io import RawObjectMissing
from co2.storage.runs import filter_needing_processing, record_processing_run

log = logging.getLogger(__name__)

STAGE = "grid"


@dataclass
class RunSummary:
    """Kết quả một lần ``run()``. Các ``*_s`` là **tổng** thời gian (cộng qua các tệp) nên khi
    chạy song song chúng có thể lớn hơn ``wall_s``."""

    start: date
    end: date
    params_hash: str
    n_files: int = 0  # tệp trong khoảng ngày
    skipped: int = 0  # đã xử lý với cùng tham số
    ok: int = 0
    ok_days: list[date] = field(default_factory=list)  # ngày của các tệp OK (để gộp lưới tháng)
    errors: list[tuple[str, str]] = field(default_factory=list)  # (tên tệp, lỗi)
    missing: list[str] = field(default_factory=list)  # tên tệp RAW đã mất khỏi S3 (chỉ cảnh báo)
    wall_s: float = 0.0
    download_s: float = 0.0  # tải RAW từ S3 (worker)
    read_s: float = 0.0  # đọc HDF5 + cắt AOI (worker)
    compute_s: float = 0.0  # QC + gộp lưới (worker)
    write_s: float = 0.0  # ghi Zarr + Parquet + processing_runs (driver)
    n_soundings: int = 0  # tổng sounding sau QC của các tệp OK

    @property
    def n_errors(self) -> int:
        return len(self.errors)

    @property
    def n_missing(self) -> int:
        return len(self.missing)

    def format(self) -> str:
        head = (
            f"[m4] {self.start} → {self.end}: {self.n_files} tệp, bỏ qua {self.skipped}, "
            f"OK {self.ok}, lỗi {self.n_errors}, thiếu RAW {self.n_missing}, {self.wall_s:.1f}s "
            f"(tải {self.download_s:.1f}s, đọc {self.read_s:.1f}s, tính {self.compute_s:.1f}s, "
            f"ghi {self.write_s:.1f}s)"
        )
        lines = [head]
        lines += [f"  LỖI {name}: {err}" for name, err in self.errors]
        lines += [f"  CẢNH BÁO RAW không còn trên S3: {name}" for name in self.missing]
        return "\n".join(lines)


# ---------------------------------------------------------------- worker
def process_raw_file(
    task: RawTask,
    params: Params,
    tmp_root: str | None = None,
    fs=None,
) -> dict:
    """Xử lý một tệp RAW (chạy trên worker). **Không ghi gì**, không ném lỗi: lỗi nằm trong kết quả.

    Trả ``dict`` (gửi về driver được): ``status`` (``OK``/``ERROR``/``MISSING`` = RAW đã mất khỏi S3), thời gian từng bước, và nếu OK:
    ``n_total, n_aoi, n_qc, n_cells``, ``grids`` (lưới ngày), ``soundings`` (DataFrame sau QC).
    """
    t0 = time.perf_counter()
    res: dict = {"status": "OK", "raw_file_id": task.raw_file_id, "file_name": task.file_name}
    try:
        raw = read_raw(task, params.aoi, tmp_root=tmp_root, fs=fs)
        t1 = time.perf_counter()
        df = apply_qc(raw.df, params)
        grids = gridding.grid_day(df, params)
        res.update(
            n_total=raw.n_total,
            n_aoi=len(raw.df),
            n_qc=len(df),
            n_cells=int((grids["n_obs"] > 0).sum()),
            grids=grids,
            soundings=df,
            download_s=raw.download_s,
            read_s=raw.read_s,
            compute_s=round(time.perf_counter() - t1, 4),
        )
    except RawObjectMissing as e:  # danh mục còn nhưng object đã mất: cảnh báo, không phải lỗi
        res.update(status="MISSING", error=f"RAW không còn trên S3: {e}")
    except Exception as e:  # noqa: BLE001 - cách ly lỗi: không chặn các tệp khác
        res.update(
            status="ERROR",
            error=f"{type(e).__name__}: {e}",
            trace=traceback.format_exc(limit=4),
        )
    res["elapsed_s"] = round(time.perf_counter() - t0, 4)
    return res


# ---------------------------------------------------------------- driver
def run(
    start: date,
    end: date,
    params: Params | None = None,
    *,
    client=None,
    force: bool = False,
    write_soundings: bool = True,
    record_runs: bool = True,
    source: str = domain.OCO2_SOURCE,
    product: str | None = None,
    version: str | None = None,
    layout: Layout = DEFAULT_LAYOUT,
    tmp_root: str | Path | None = None,
    engine=None,
    fs=None,
) -> RunSummary:
    """Xử lý các tệp RAW trong ``[start, end]`` → lưới ngày + sounding (xem docstring module).

    ``client=None``: chạy tuần tự trong tiến trình hiện tại (test, gỡ lỗi); truyền
    ``dask.distributed.Client`` để chạy song song (``fs`` chỉ dùng khi tuần tự, vì không gửi sang
    worker được). ``product=None`` → sản phẩm mặc định của ``source``; ``version=None`` → mọi phiên
    bản (mỗi ngày vẫn một tệp; Parquet ghi đúng phiên bản của tệp, xem ``RawTask.version``).
    ``write_soundings=False`` bỏ qua Parquet (benchmark chỉ lưới).
    ``record_runs=False`` không ghi ``processing_runs`` (benchmark không được làm bẩn lịch sử; nên
    đi kèm ``force=True`` và một ``layout`` tạm).
    """
    params = params or Params()
    phash = params.hash()
    summary = RunSummary(start, end, phash)

    tasks = discover(start, end, source=source, product=product, version=version, engine=engine)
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
        "%d tệp trong khoảng, bỏ qua %d (đã xử lý cùng tham số), xử lý %d",
        len(tasks),
        summary.skipped,
        len(todo),
    )
    if not todo:
        return summary

    init_grid_store(params, source=source, version=version, layout=layout)

    t0 = time.perf_counter()
    for task, res in _results(todo, params, client, tmp_root, fs):
        t_w = time.perf_counter()
        _handle(
            task,
            res,
            params,
            summary,
            write_soundings,
            record_runs,
            source,
            layout,
            engine,
        )
        summary.write_s += time.perf_counter() - t_w
    summary.wall_s = round(time.perf_counter() - t0, 3)
    summary.write_s = round(summary.write_s, 3)
    for k in ("download_s", "read_s", "compute_s"):
        setattr(summary, k, round(getattr(summary, k), 3))
    return summary


def _results(todo, params, client, tmp_root, fs):
    """Sinh ``(task, kết quả)`` theo thứ tự hoàn thành. Worker chết/lỗi hạ tầng → kết quả ERROR."""
    tmp = None if tmp_root is None else str(tmp_root)
    if client is None:
        for t in todo:
            yield t, process_raw_file(t, params, tmp, fs)
        return

    from dask.distributed import as_completed

    futures = client.map(process_raw_file, todo, params=params, tmp_root=tmp, pure=False)
    by_future = dict(zip(futures, todo, strict=True))
    for fut in as_completed(futures):
        t = by_future[fut]
        try:
            yield t, fut.result()
        except Exception as e:  # noqa: BLE001 - vd KilledWorker: chỉ tệp đó lỗi
            yield t, {"status": "ERROR", "error": f"{type(e).__name__}: {e}", "elapsed_s": None}


def _handle(
    task, res, params, summary, write_soundings, record_runs, source, layout, engine
) -> None:
    """Ghi kết quả của một tệp (driver) và ghi ``processing_runs``. Không ném lỗi của tệp."""
    status, error = res["status"], res.get("error") or "lỗi không rõ"
    if status == "OK":
        try:
            if write_soundings:
                write_soundings_day(
                    res["soundings"],
                    day=task.day,
                    params=params,
                    source=source,
                    version=task.version,
                    layout=layout,
                )
            write_grid_day(params, task.day, res["grids"], source=source, layout=layout)
        except Exception as e:  # noqa: BLE001 - lỗi ghi của một tệp: ghi ERROR, chạy tiếp
            status, error = "ERROR", f"ghi kết quả lỗi: {type(e).__name__}: {e}"
            log.error("%s: %s", task.file_name, error)

    for k in ("download_s", "read_s", "compute_s"):
        setattr(summary, k, getattr(summary, k) + (res.get(k) or 0.0))

    if status == "OK":
        summary.ok += 1
        summary.ok_days.append(task.day)
        summary.n_soundings += res["n_qc"]
        log.info(
            "OK  %s aoi=%d qc=%d cells=%d (%.2fs)",
            task.day,
            res["n_aoi"],
            res["n_qc"],
            res["n_cells"],
            res["elapsed_s"],
        )
    elif status == "MISSING":
        # Không ghi processing_runs (không có trạng thái "thiếu"; ghi ERROR sẽ làm run failed mãi)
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
        n_aoi=res.get("n_aoi"),
        n_qc=res.get("n_qc"),
        n_cells=res.get("n_cells"),
        elapsed_s=res.get("elapsed_s"),
        engine=engine,
    )


__all__ = ["STAGE", "RunSummary", "process_raw_file", "run"]
