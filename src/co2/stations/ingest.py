"""Bước 1 – ``ingest``: CSV trạm cục bộ → RAW bất biến (``raw/stations/<batch>/...``) + ``raw_files``.

Thứ tự **tải lên rồi mới đăng ký** (như ``co2.ingestion.registrar``): lỡ dừng giữa chừng thì chỉ
thừa một object, chạy lại nhận ra cùng nội dung và bỏ qua.

- Loại tệp nhận dạng bằng **dòng tiêu đề**, không bằng tên: ``measurements`` (có ``stationCode``
  và ``getTime``) hoặc ``catalog`` (có ``stationCode``, ``stationName`` và ``latitude``).
  CSV khác được liệt kê ở ``skipped``, không nhập.
- Tên tệp được làm sạch để hợp lệ làm đoạn đường dẫn object (``paths._segment``).
- Chưa áp quy tắc múi giờ/đơn vị nào ở bước này: ``time_start/time_end`` để trống.
- Lỗi một tệp (nội dung đổi so với bản đã nhập, tên trùng sau khi làm sạch...) thành ``error``,
  không chặn các tệp khác.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path

from co2.storage import file_sha256, paths, register_raw_file, upload_file

SOURCE = "station"
PRODUCT_MEASUREMENTS = "measurements"
PRODUCT_CATALOG = "catalog"

_BAD_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_file_name(name: str) -> str:
    """Thay mọi ký tự ngoài ``[A-Za-z0-9._-]`` bằng ``_`` (gộp liên tiếp), bỏ ``_``/``.`` ở đầu tên.

    ``"Du_lieu_Tram_Full_fixed (1).csv"`` → ``"Du_lieu_Tram_Full_fixed_1.csv"``.
    """
    out = _BAD_CHARS.sub("_", name)
    out = re.sub(r"_{2,}", "_", out).lstrip("_.")
    out = out.replace("_.", ".")  # "x (1).csv" → "x_1_.csv" → "x_1.csv"
    if not out:
        raise ValueError(f"không làm sạch được tên tệp {name!r}")
    return out


def classify_csv(path: str | Path, *, strict: bool = False) -> str | None:
    """``"measurements"``, ``"catalog"`` hoặc ``None`` (CSV lạ / không đọc được), theo dòng tiêu đề.

    Chỉ giải mã **dòng tiêu đề** (không phải cả khối đệm đầu), nên tệp có thân hỏng byte vẫn được
    nhận dạng và để bước ``process`` báo lỗi. ``strict=True``: tiêu đề không phải UTF-8 thì ném
    ``UnicodeDecodeError`` thay vì trả ``None`` (``ingest`` dùng để báo lỗi chứ không bỏ qua lặng lẽ).
    """
    try:
        with open(path, "rb") as f:
            first = f.readline()
        header = next(csv.reader([first.decode("utf-8-sig")]), None)
    except UnicodeDecodeError:
        if strict:
            raise
        return None
    except (OSError, csv.Error):
        return None
    cols = {c.strip() for c in header or []}
    if {"stationCode", "getTime"} <= cols:
        return PRODUCT_MEASUREMENTS
    if {"stationCode", "stationName", "latitude"} <= cols:
        return PRODUCT_CATALOG
    return None


@dataclass(frozen=True)
class IngestFileResult:
    source_name: str  # tên tệp nguồn
    file_name: str  # tên trong RAW (đã làm sạch)
    kind: str | None
    raw_file_id: int | None
    created: bool  # dòng raw_files mới
    uploaded: bool  # object S3 vừa được ghi
    error: str | None


@dataclass(frozen=True)
class IngestSummary:
    batch: str
    results: tuple[IngestFileResult, ...]
    skipped: tuple[str, ...]

    @property
    def n_new(self) -> int:
        return sum(1 for r in self.results if r.created and not r.error)

    @property
    def n_errors(self) -> int:
        return sum(1 for r in self.results if r.error)

    @property
    def exit_code(self) -> int:
        return 1 if self.n_errors else 0

    def format(self) -> str:
        head = (
            f"[ingest trạm] batch={self.batch}: {len(self.results)} tệp, {self.n_new} mới, "
            f"{self.n_errors} lỗi, {len(self.skipped)} CSV lạ bị bỏ qua"
        )
        lines = [head]
        for r in self.results:
            state = f"LỖI: {r.error}" if r.error else ("mới" if r.created else "đã có")
            lines.append(f"  {r.kind or '?':<12} {r.file_name}  [{state}]")
        lines += [f"  bỏ qua: {n}" for n in self.skipped]
        return "\n".join(lines)


def ingest_stations(
    src_dir: str | Path, *, batch: str = "v1", engine=None, fs=None
) -> IngestSummary:
    """Nhập mọi CSV trạm trong ``src_dir`` (không đệ quy) vào ``raw/stations/<batch>/``."""
    src = Path(src_dir)
    if not src.is_dir():
        raise NotADirectoryError(f"không phải thư mục: {src}")
    version = paths.normalize_version(batch)

    results: list[IngestFileResult] = []
    skipped: list[str] = []
    used: dict[str, str] = {}
    for f in sorted(src.glob("*.csv")):
        try:
            kind = classify_csv(f, strict=True)
        except UnicodeDecodeError:
            results.append(
                IngestFileResult(
                    f.name, f.name, None, None, False, False,
                    f"{f.name}: dòng tiêu đề không phải UTF-8 (lưu lại CSV dạng UTF-8)",
                )
            )  # fmt: skip
            continue
        if kind is None:
            skipped.append(f.name)
            continue
        name = f.name
        try:
            name = sanitize_file_name(f.name)
            if name in used:
                raise ValueError(f"tên sau khi làm sạch trùng với tệp {used[name]!r}")
            used[name] = f.name
            key = paths.raw_station(version, name)
            checksum = file_sha256(f)
            up = upload_file(f, key, checksum=checksum, fs=fs)
            reg = register_raw_file(
                source=SOURCE,
                product=kind,
                version=version,
                file_name=name,
                object_key=key,
                size_bytes=f.stat().st_size,
                checksum=checksum,
                engine=engine,
            )
        except (FileExistsError, ValueError, OSError) as e:
            results.append(
                IngestFileResult(f.name, name, kind, None, False, False, f"{f.name}: {e}")
            )
            continue
        results.append(
            IngestFileResult(f.name, name, kind, reg.id, reg.created, up.transferred, None)
        )
    return IngestSummary(version, tuple(results), tuple(skipped))
