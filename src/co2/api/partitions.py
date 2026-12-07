"""Cây phân vùng sounding (`GET /admin/partitions`, U2.5): nguồn → năm → tháng → tệp.

Đọc ``processed/soundings/source=<nguồn>/year=YYYY/month=MM/part-YYYYMMDD.parquet`` (bố cục do
:mod:`co2.storage.paths`). Một lần liệt kê (``find(detail=True)``) cho kích thước và dấu thời gian;
**số sounding lấy từ footer Parquet** (``num_rows``, chỉ đọc vài chục KB cuối tệp), không quét dữ liệu.
Footer của một tệp không đổi nếu (đường dẫn, kích thước, ETag/thời gian sửa) không đổi, nên số đã đọc được
nhớ trong bộ nhớ; các lần sau chỉ đọc footer của tệp mới/đã ghi đè.

Endpoint là ``def`` (s3fs/pyarrow đồng bộ) nên FastAPI chạy trong threadpool.
"""

from __future__ import annotations

import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import pyarrow.parquet as pq
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from co2.api.deps import get_partitions
from co2.storage import paths
from co2.storage.config import ConfigError
from co2.storage.s3 import get_filesystem

log = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])

_PART = re.compile(
    r"source=(?P<source>[^/]+)/year=(?P<year>\d{4})/month=(?P<month>\d{2})/part-(?P<day>\d{8})\.parquet$"
)
# Số luồng đọc footer song song (mỗi footer là một lượt GET có Range lên S3).
FOOTER_WORKERS = 8


class PartitionError(RuntimeError):
    """Không liệt kê được kho (object storage không truy cập được, thiếu cấu hình...). API trả 503;
    thông báo không chứa khóa/chi tiết kết nối."""


class FileNode(BaseModel):
    name: str
    day: str  # YYYY-MM-DD, lấy từ tên tệp
    size_bytes: int
    n_soundings: int | None  # null: không đọc được footer (xem `error`)
    error: str | None = None


class _Totals(BaseModel):
    n_files: int
    size_bytes: int
    n_soundings: int  # tổng các tệp đọc được
    n_unreadable: int  # số tệp không đọc được footer (không tính vào n_soundings)


class MonthNode(_Totals):
    month: int
    files: list[FileNode]


class YearNode(_Totals):
    year: int
    months: list[MonthNode]


class SourceNode(_Totals):
    source: str
    years: list[YearNode]


class PartitionTree(BaseModel):
    sources: list[SourceNode]


@dataclass(frozen=True)
class _Entry:
    source: str
    year: int
    month: int
    day: str
    path: str
    size: int
    stamp: str | None  # ETag (S3) hoặc mtime (cục bộ), để biết tệp đã bị ghi đè chưa


def _totals(files: list[FileNode]) -> dict[str, int]:
    return {
        "n_files": len(files),
        "size_bytes": sum(f.size_bytes for f in files),
        "n_soundings": sum(f.n_soundings or 0 for f in files),
        "n_unreadable": sum(f.n_soundings is None for f in files),
    }


class PartitionStore:
    """Điểm liệt kê phân vùng của API. ``root=None`` → S3 (cấu hình từ môi trường); ``root`` → thư mục
    cục bộ cùng bố cục ``processed/soundings/...`` (cho test). Không kết nối gì khi khởi tạo."""

    def __init__(self, root: str | Path | None = None) -> None:
        self._root = None if root is None else Path(root).resolve().as_posix().rstrip("/")
        self._lock = threading.Lock()
        self._counts: dict[tuple[str, int, str | None], int] = {}

    @classmethod
    def from_env(cls) -> PartitionStore:
        return cls()

    def close(self) -> None:
        with self._lock:
            self._counts.clear()

    def _fs(self):
        if self._root is None:
            return get_filesystem()
        import fsspec

        return fsspec.filesystem("file")

    def _location(self) -> str:
        base = paths.soundings_root()
        return base if self._root is None else f"{self._root}/{base}"

    def _list(self, source: str | None) -> list[_Entry]:
        fs = self._fs()
        fs.invalidate_cache()  # s3fs nhớ danh sách thư mục: tệp mới do M4 ghi phải hiện ngay
        base = self._location()
        if not fs.exists(base):
            return []
        entries: list[_Entry] = []
        for path, info in fs.find(base, detail=True).items():
            m = _PART.search(path.replace("\\", "/"))
            if not m or (source and m["source"] != source):
                continue
            day = m["day"]
            stamp = info.get("ETag") or info.get("mtime") or info.get("LastModified")
            entries.append(
                _Entry(
                    source=m["source"],
                    year=int(m["year"]),
                    month=int(m["month"]),
                    day=f"{day[:4]}-{day[4:6]}-{day[6:]}",
                    path=path,
                    size=int(info.get("size") or 0),
                    stamp=None if stamp is None else str(stamp),
                )
            )
        return entries

    def _rows(self, e: _Entry) -> int:
        key = (e.path, e.size, e.stamp)
        with self._lock:
            hit = self._counts.get(key)
        if hit is not None:
            return hit
        with self._fs().open(e.path, "rb") as f:
            n = pq.ParquetFile(f).metadata.num_rows
        with self._lock:
            self._counts[key] = n
        return n

    def _file(self, e: _Entry) -> FileNode:
        try:
            n, err = self._rows(e), None
        except Exception as exc:  # tệp hỏng/bị xóa giữa chừng: báo ở tệp đó, không hỏng cả cây
            log.warning("partitions: không đọc được footer %s", e.path, exc_info=True)
            n, err = None, f"Không đọc được footer Parquet ({type(exc).__name__})"
        return FileNode(
            name=e.path.rsplit("/", 1)[-1],
            day=e.day,
            size_bytes=e.size,
            n_soundings=n,
            error=err,
        )

    def tree(self, source: str | None = None) -> PartitionTree:
        try:
            entries = self._list(source)
            with ThreadPoolExecutor(FOOTER_WORKERS) as pool:
                nodes = list(pool.map(self._file, entries))
        except ConfigError as exc:
            raise PartitionError(f"Thiếu cấu hình object storage: {exc}") from exc
        except Exception as exc:  # s3fs/botocore ném nhiều loại lỗi
            log.warning("partitions: không liệt kê được object storage", exc_info=True)
            raise PartitionError(
                "Không đọc được kho phân vùng (object storage không truy cập được)"
            ) from exc

        grouped: dict[str, dict[int, dict[int, list[FileNode]]]] = {}
        for e, node in zip(entries, nodes, strict=True):
            grouped.setdefault(e.source, {}).setdefault(e.year, {}).setdefault(e.month, []).append(
                node
            )

        sources: list[SourceNode] = []
        for src in sorted(grouped):
            years: list[YearNode] = []
            for yr in sorted(grouped[src]):
                months = [
                    MonthNode(month=mo, files=sorted(fs_, key=lambda f: f.day), **_totals(fs_))
                    for mo, fs_ in sorted(grouped[src][yr].items())
                ]
                all_files = [f for mo in months for f in mo.files]
                years.append(YearNode(year=yr, months=months, **_totals(all_files)))
            all_files = [f for y in years for m in y.months for f in m.files]
            sources.append(SourceNode(source=src, years=years, **_totals(all_files)))
        return PartitionTree(sources=sources)


PartitionsDep = Annotated[PartitionStore, Depends(get_partitions)]


@router.get("/partitions", response_model=PartitionTree, summary="Cây phân vùng sounding trên S3")
def get_partitions_tree(
    store: PartitionsDep,
    source: Annotated[str | None, Query(max_length=32, pattern=r"^[A-Za-z0-9._-]+$")] = None,
) -> PartitionTree:
    """Nguồn → năm → tháng → tệp, kèm số tệp, dung lượng và số sounding (từ footer Parquet). Kho trống → danh
    sách rỗng. Tệp không đọc được footer vẫn có mặt (`n_soundings=null`, `error`) và đếm vào `n_unreadable`."""
    return store.tree(source)


__all__ = ["PartitionError", "PartitionStore", "router"]
