"""Bước 2 – ``process``: RAW trạm → Parquet số đo + bảng Postgres ``stations`` + ``processing_runs``.

- Chọn tệp RAW của batch (``raw_files``, ``source='station'``) chưa có dòng ``OK`` cùng
  ``params_hash`` ở stage ``station``; đổi ``StationParams`` thì băm đổi và xử lý lại từ RAW.
- Danh mục được xử lý trước số đo (để ``has_measurements`` có dòng mà đặt). Danh mục có băm
  riêng (``catalog_hash``) và **không** chịu ``--force``: nạp lại sẽ ghi đè chỉnh sửa tay trên UI.
- Mỗi tệp số đo → ``processed/stations/measurements/station_id=<mã>/part-0.parquet`` (ghi đè
  nguyên tệp nên idempotent). Parquet ghi kèm metadata ``co2_raw_file_id`` (tệp RAW sở hữu trạm):
  tệp RAW **khác** cùng mã trạm (cùng lượt, lượt sau hay batch khác) thì ``ERROR``, không ghi đè.
  Muốn chuyển quyền: xóa thư mục ``station_id=<mã>`` rồi chạy lại.
- Lỗi một tệp thành dòng ``ERROR`` (kèm lý do), các tệp khác vẫn chạy; lần sau tự thử lại.
- ``has_measurements`` được đặt cho **mọi** trạm đang có Parquet (không chỉ trạm vừa ghi), nên
  lượt chạy nào cũng tự vá được trường hợp danh mục nạp sau số đo.
"""

from __future__ import annotations

import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from co2.stations.catalog_file import parse_catalog
from co2.stations.ingest import PRODUCT_CATALOG, PRODUCT_MEASUREMENTS, SOURCE
from co2.stations.normalize import NormalizeStats, normalize_measurements
from co2.stations.params import DEFAULT_PARAMS, STAGE, StationParams, catalog_hash
from co2.storage import (
    download_file,
    filter_needing_processing,
    get_filesystem,
    list_raw_files,
    mark_has_measurements,
    paths,
    record_processing_run,
    upsert_stations,
)
from co2.storage.parquet_io import read_parquet_metadata, write_parquet

OWNER_KEY = "co2_raw_file_id"


@dataclass(frozen=True)
class ProcessFileResult:
    raw_file_id: int
    file_name: str
    kind: str
    status: str  # OK | ERROR | SKIPPED
    station_id: str | None
    n_rows: int
    error: str | None
    warnings: tuple[str, ...] = ()  # dòng bị bỏ, cột lạ... (tệp vẫn OK)


@dataclass(frozen=True)
class ProcessSummary:
    batch: str
    results: tuple[ProcessFileResult, ...]
    stations_upserted: int
    unknown_stations: tuple[str, ...]  # có số đo nhưng không có trong danh mục

    @property
    def n_ok(self) -> int:
        return sum(1 for r in self.results if r.status == "OK")

    @property
    def n_skipped(self) -> int:
        return sum(1 for r in self.results if r.status == "SKIPPED")

    @property
    def n_errors(self) -> int:
        return sum(1 for r in self.results if r.status == "ERROR")

    @property
    def exit_code(self) -> int:
        return 1 if self.n_errors else 0

    def format(self) -> str:
        head = (
            f"[process trạm] batch={self.batch}: {self.n_ok} OK, {self.n_skipped} bỏ qua, "
            f"{self.n_errors} lỗi; {self.stations_upserted} trạm vào bảng stations"
        )
        lines = [head]
        for r in self.results:
            extra = f"LỖI: {r.error}" if r.error else f"{r.n_rows} dòng"
            lines.append(f"  {r.status:<7} {r.kind:<12} {r.file_name}  [{extra}]")
            lines += [f"          CẢNH BÁO: {w}" for w in r.warnings]
        if self.unknown_stations:
            lines.append(
                f"  trạm có số đo nhưng không có trong danh mục: {', '.join(self.unknown_stations)}"
            )
        return "\n".join(lines)


def _warnings(st: NormalizeStats) -> tuple[str, ...]:
    out = []
    if st.n_bad_time:
        out.append(f"{st.n_bad_time} dòng getTime sai định dạng YYYY-MM-DDTHH:MM:SS bị bỏ")
    if st.ignored_columns:
        out.append(f"cột không nhận dạng bị bỏ: {', '.join(st.ignored_columns)}")
    if st.n_non_numeric:
        out.append(f"{st.n_non_numeric} ô không phải số bị bỏ")
    return tuple(out)


def _parquet_path(prefix: str, station_id: str) -> str:
    return prefix + paths.station_measurements_of(station_id)[len(paths.PROCESSED) :]


def _existing_station_ids(prefix: str, fs) -> set[str]:
    """Mã trạm đang có thư mục ``station_id=<mã>`` dưới ``<prefix>/stations/measurements``."""
    root = f"{prefix}/stations/measurements"
    fs.invalidate_cache(root)
    try:
        entries = fs.ls(root, detail=False)
    except FileNotFoundError:
        return set()
    return {e.rsplit("station_id=", 1)[1] for e in entries if "station_id=" in e}


def process_stations(
    *,
    batch: str = "v1",
    params: StationParams = DEFAULT_PARAMS,
    force: bool = False,
    prefix: str = paths.PROCESSED,
    engine=None,
    fs=None,
) -> ProcessSummary:
    """Xử lý các tệp RAW trạm của ``batch``. ``prefix`` thay tiền tố ``processed`` (cho test)."""
    fs = fs or get_filesystem()
    version = paths.normalize_version(batch)
    records = list_raw_files(source=SOURCE, version=version, status="REGISTERED", engine=engine)
    ordered = [
        r
        for kind in (PRODUCT_CATALOG, PRODUCT_MEASUREMENTS)
        for r in sorted((x for x in records if x.product == kind), key=lambda x: x.id)
    ]
    names = {r.id: r.file_name for r in records}
    todo = set(
        filter_needing_processing(
            [r.id for r in ordered if r.product == PRODUCT_MEASUREMENTS],
            stage=STAGE,
            params_hash=params.hash(),
            force=force,
            engine=engine,
        )
    ) | set(
        filter_needing_processing(
            [r.id for r in ordered if r.product == PRODUCT_CATALOG],
            stage=STAGE,
            params_hash=catalog_hash(),
            engine=engine,
        )
    )

    results: list[ProcessFileResult] = []
    n_stations = 0
    for rec in ordered:
        if rec.id not in todo:
            results.append(
                ProcessFileResult(rec.id, rec.file_name, rec.product, "SKIPPED", None, 0, None)
            )
            continue
        t0 = time.perf_counter()
        station_id, n_rows, n_qc, warns = None, 0, None, ()
        run_hash = catalog_hash() if rec.product == PRODUCT_CATALOG else params.hash()
        try:
            with tempfile.TemporaryDirectory(prefix="co2_station_") as tmp:
                local = Path(tmp) / rec.file_name
                download_file(rec.object_key, local, expected_checksum=rec.checksum, fs=fs)
                if rec.product == PRODUCT_CATALOG:
                    cat = parse_catalog(local)
                    n_rows = upsert_stations(cat, engine=engine)
                    n_stations += n_rows
                else:
                    df, st = normalize_measurements(local, params)
                    if st.n_rows == 0 and st.n_bad_time > 0:
                        raise ValueError(
                            f"mọi dòng đều có getTime sai định dạng ({st.n_bad_time} dòng); "
                            "cần YYYY-MM-DDTHH:MM:SS, giờ địa phương, không có múi giờ"
                        )
                    warns = _warnings(st)
                    n_rows = len(df)
                    if n_rows:
                        station_id = str(df["station_id"].iloc[0])
                        pq_path = _parquet_path(prefix, station_id)
                        owner = (read_parquet_metadata(pq_path) or {}).get(OWNER_KEY)
                        if owner is not None and owner != str(rec.id):
                            raise ValueError(
                                f"trạm {station_id} đã thuộc tệp RAW "
                                f"{names.get(int(owner), '#' + owner)!r}; hai tệp RAW cùng mã trạm "
                                "sẽ ghi đè nhau (xóa thư mục station_id đó nếu muốn chuyển quyền)"
                            )
                        write_parquet(df, pq_path, metadata={OWNER_KEY: str(rec.id)})
                        n_qc = int((df["qc_flag"] == 0).sum())
            record_processing_run(
                raw_file_id=rec.id,
                stage=STAGE,
                params_hash=run_hash,
                status="OK",
                n_total=n_rows,
                n_qc=n_qc,
                elapsed_s=time.perf_counter() - t0,
                engine=engine,
            )
            results.append(
                ProcessFileResult(
                    rec.id, rec.file_name, rec.product, "OK", station_id, n_rows, None, warns
                )
            )
        except Exception as e:  # noqa: BLE001 - lỗi một tệp không được chặn các tệp khác
            msg = f"{type(e).__name__}: {e}"
            record_processing_run(
                raw_file_id=rec.id,
                stage=STAGE,
                params_hash=run_hash,
                status="ERROR",
                error=msg,
                elapsed_s=time.perf_counter() - t0,
                engine=engine,
            )
            results.append(
                ProcessFileResult(
                    rec.id,
                    rec.file_name,
                    rec.product,
                    "ERROR",
                    station_id,
                    0,
                    f"{rec.file_name}: {msg}",
                )
            )

    have = _existing_station_ids(prefix, fs)
    unknown = mark_has_measurements(have, engine=engine)
    return ProcessSummary(version, tuple(results), n_stations, tuple(sorted(unknown)))
