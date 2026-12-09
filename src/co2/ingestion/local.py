"""Nhập dữ liệu cục bộ theo thư mục host: quét ``*.nc4`` (OCO-2, OCO-3, ACOS GOSAT) / ``*.h5`` (GOSAT-2) → RAW + ``raw_files``.

Hai bước tách bạch để test không cần Postgres/S3:

- :func:`scan_local_files` – thuần đĩa: nhận diện nguồn/phiên bản/ngày từ **tên tệp**, lọc theo
  khoảng ngày, khử trùng theo khóa ``(source, product, version, file_name)``.
- :func:`ingest_local_dir` – đối chiếu danh mục (bỏ tệp đã có) rồi gọi ``ingest_local_file`` từng tệp.

Tệp trùng tên ở nhiều thư mục: cùng kích thước + cùng SHA-256 → giữ bản đầu (``duplicates_skipped``);
khác nội dung → **xung đột** (``conflicts``): bỏ cả khóa đó khỏi danh sách nạp và ``exit_code == 1``,
vì không biết bản nào đúng (RAW bất biến).

Module này **không** import ``co2.processing``/``orchestration``/``api`` hay thư viện nặng
(``h5py``, ``earthaccess``, ``distributed``); ``--process`` được CLI nạp muộn.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from co2 import domain
from co2.ingestion.registrar import ingest_local_file
from co2.storage import paths
from co2.storage.catalog import list_raw_files
from co2.storage.raw_io import file_sha256

log = logging.getLogger(__name__)

SOURCES = ("all", *domain.SOUNDING_SOURCES)
_SUFFIX_BY_SOURCE = {s: domain.SOURCES[s].suffix for s in domain.SOUNDING_SOURCES}

Key = tuple[str, str, str, str]  # (source, product, version, file_name)


@dataclass(frozen=True)
class LocalCandidate:
    """Một tệp hợp lệ về tên, sẵn sàng nạp."""

    path: Path
    source: str
    product: str
    version: str
    day: date

    @property
    def key(self) -> Key:
        return (self.source, self.product, self.version, self.path.name)


@dataclass
class ScanResult:
    """Kết quả quét thư mục (chưa chạm Postgres/S3)."""

    candidates: list[LocalCandidate] = field(default_factory=list)
    duplicates_skipped: int = 0  # trùng tên và trùng nội dung (giữ bản đầu)
    conflicts: list[str] = field(default_factory=list)  # trùng tên nhưng khác nội dung
    ignored: list[str] = field(default_factory=list)  # tên tệp .nc4/.h5 không khớp quy tắc tên


@dataclass
class LocalIngestSummary:
    """Kết quả một lượt nhập thư mục cục bộ."""

    src_dir: Path
    dry_run: bool = False
    found: int = 0  # số khóa tệp hợp lệ (sau khử trùng, sau lọc ngày)
    duplicates_skipped: int = 0
    skipped_existing: int = 0  # đã có trong danh mục (không nạp lại)
    ignored: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)  # (dry-run) tệp sẽ nạp
    registered: int = 0
    unchanged: int = 0
    rejected: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    scanned: list[LocalCandidate] = field(default_factory=list)  # mọi tệp hợp lệ đã quét

    @property
    def exit_code(self) -> int:
        """0: ổn; 1: có xung đột trên đĩa, tệp REJECTED hoặc lỗi."""
        return 1 if (self.conflicts or self.rejected or self.failed) else 0

    def day_range_by_source(self) -> dict[str, tuple[date, date]]:
        """Khoảng ngày (nhỏ nhất, lớn nhất) theo nguồn, tính trên **mọi** tệp hợp lệ đã quét
        (kể cả tệp đã ``REGISTERED`` từ trước) để ``--process`` phủ đúng phạm vi quét."""
        out: dict[str, tuple[date, date]] = {}
        for c in self.scanned:
            lo, hi = out.get(c.source, (c.day, c.day))
            out[c.source] = (min(lo, c.day), max(hi, c.day))
        return out

    def format(self) -> str:
        head = f"[local] {self.src_dir}" + (" (dry-run)" if self.dry_run else "")
        tail = (
            f"sẽ nạp {len(self.pending)}"
            if self.dry_run
            else f"đăng ký mới {self.registered}, REJECTED {len(self.rejected)}, "
            f"lỗi {len(self.failed)}"
        )
        stats = (
            f"  tìm thấy {self.found}, trùng trên đĩa {self.duplicates_skipped}, "
            f"đã có {self.skipped_existing}, bỏ qua tên lạ {len(self.ignored)}, "
            f"xung đột {len(self.conflicts)}, {tail}"
        )
        lines = [head, stats]
        lines += [f"  sẽ nạp: {n}" for n in self.pending]
        lines += [f"  XUNG ĐỘT (đã bỏ qua): {c}" for c in self.conflicts]
        lines += [f"  REJECTED {n}: {why}" for n, why in self.rejected]
        lines += [f"  LỖI {n}: {why}" for n, why in self.failed]
        return "\n".join(lines)


def _same_content(a: Path, b: Path) -> bool:
    if a.stat().st_size != b.stat().st_size:
        return False
    return file_sha256(a) == file_sha256(b)


def scan_local_files(
    src_dir: str | Path,
    *,
    source: str = "all",
    start: date | None = None,
    end: date | None = None,
    version: str | None = None,
) -> ScanResult:
    """Quét đệ quy ``src_dir`` (xem docstring module). Chỉ đọc đĩa."""
    root = Path(src_dir)
    if source not in SOURCES:
        raise ValueError(f"source phải thuộc {SOURCES}, nhận được {source!r}")
    if version is not None and source == "all":
        raise ValueError("version chỉ dùng được khi chọn một nguồn cụ thể (không dùng với 'all')")
    if not root.is_dir():
        raise ValueError(f"không phải thư mục: {root}")

    wanted = [s for s in _SUFFIX_BY_SOURCE if source in ("all", s)]
    suffixes = {_SUFFIX_BY_SOURCE[s] for s in wanted}
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in suffixes)

    res = ScanResult()
    first: dict[Key, LocalCandidate] = {}
    conflicted: set[Key] = set()
    for p in files:
        try:
            src_name = domain.detect_sounding_source(p.name)
            day = domain.sounding_day_from_name(src_name, p.name)
            ver = paths.normalize_version(
                version or domain.sounding_version_from_name(src_name, p.name)
            )
        except ValueError:
            res.ignored.append(p.name)
            continue
        if src_name not in wanted or p.suffix.lower() != _SUFFIX_BY_SOURCE[src_name]:
            continue  # tệp của nguồn khác (hoặc đuôi lệch nguồn): không thuộc lượt này
        if (start is not None and day < start) or (end is not None and day > end):
            continue

        cand = LocalCandidate(p, src_name, domain.default_product_for(src_name), ver, day)
        prev = first.get(cand.key)
        if prev is None:
            first[cand.key] = cand
            res.candidates.append(cand)
        elif _same_content(prev.path, p):
            res.duplicates_skipped += 1
        else:
            msg = f"{p.name}: {prev.path} khác {p}"
            log.error("xung đột tệp trùng tên: %s", msg)
            res.conflicts.append(msg)
            if cand.key not in conflicted:
                conflicted.add(cand.key)
                res.candidates = [c for c in res.candidates if c.key != cand.key]
    return res


def ingest_local_dir(
    src_dir: str | Path,
    *,
    source: str = "all",
    start: date | None = None,
    end: date | None = None,
    limit: int | None = None,
    version: str | None = None,
    dry_run: bool = False,
    retry_rejected: bool = False,
    engine=None,
    fs=None,
) -> LocalIngestSummary:
    """Quét ``src_dir`` rồi nạp các tệp chưa có trong danh mục. Một tệp lỗi không chặn tệp khác."""
    scan = scan_local_files(src_dir, source=source, start=start, end=end, version=version)
    summary = LocalIngestSummary(
        src_dir=Path(src_dir),
        dry_run=dry_run,
        found=len(scan.candidates),
        duplicates_skipped=scan.duplicates_skipped,
        ignored=scan.ignored,
        conflicts=scan.conflicts,
        scanned=list(scan.candidates),
    )

    known: dict[Key, str] = {
        (r.source, r.product, r.version, r.file_name): r.status
        for r in list_raw_files(engine=engine)
    }
    todo: list[LocalCandidate] = []
    for c in scan.candidates:
        status = known.get(c.key)
        if status == "REGISTERED" or (status == "REJECTED" and not retry_rejected):
            summary.skipped_existing += 1
        else:
            todo.append(c)
    if limit is not None:
        todo = todo[: max(limit, 0)]

    if dry_run:
        summary.pending = [str(c.path) for c in todo]
        return summary

    for i, c in enumerate(todo, 1):
        log.info("[%d/%d] %s", i, len(todo), c.path)
        try:
            r = ingest_local_file(
                c.path,
                source=c.source,
                product=c.product,
                version=c.version,
                engine=engine,
                fs=fs,
            )
        except Exception as e:  # noqa: BLE001 - một tệp lỗi không được chặn các tệp khác
            log.error("%s: %s: %s", c.path.name, type(e).__name__, e)
            summary.failed.append((c.path.name, f"{type(e).__name__}: {e}"))
            continue
        if r.status == "REJECTED":
            summary.rejected.append((c.path.name, r.reject_reason or ""))
        elif r.created:
            summary.registered += 1
        else:
            summary.unchanged += 1
    return summary
