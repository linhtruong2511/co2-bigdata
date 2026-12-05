"""M1.5 Raw Writer & Registrar: kiểm tra một tệp OCO-2 Lite cục bộ, đưa vào RAW, đăng ký `raw_files`.

Dùng chung cho tệp vừa tải (4.5) và dữ liệu cũ trên đĩa (4.4), để hai nguồn đăng ký giống hệt nhau.

Thứ tự **tải lên rồi mới đăng ký**: lỡ dừng giữa chừng thì chỉ thừa một object (lần chạy lại
nhận ra đã có cùng nội dung và bỏ qua), chứ không có dòng danh mục trỏ vào object chưa tồn tại.

Kết quả theo từng trường hợp (khóa = `source, product, version, file_name`):

| Tệp cục bộ | Danh mục đang có      | Hành động                                              |
| ---------- | --------------------- | ------------------------------------------------------ |
| hợp lệ     | chưa có               | tải lên + đăng ký REGISTERED                           |
| hợp lệ     | REGISTERED, cùng nội dung | không đổi gì (bảo đảm object còn đó)               |
| hợp lệ     | REGISTERED, khác nội dung | `FileExistsError` (RAW bất biến, cần người xem xét) |
| hợp lệ     | REJECTED              | tải lên + chuyển thành REGISTERED (tải lại bản đã sửa) |
| hỏng       | chưa có               | đăng ký REJECTED + lý do, **không** tải lên            |
| hỏng       | đã có                 | không đổi gì (giữ bản ghi cũ)                          |
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from co2 import domain
from co2.ingestion.validator import LiteInfo, validate_lite
from co2.storage import paths
from co2.storage.catalog import get_raw_file, register_raw_file, replace_rejected_raw_file
from co2.storage.raw_io import upload_file

# oco2_LtCO2_260101_B11300Ar_260529211516s.nc4 → ngày 2026-01-01
_OCO2_NAME = re.compile(r"^oco2_LtCO2_(\d{2})(\d{2})(\d{2})_")


@dataclass(frozen=True)
class IngestResult:
    """Kết quả xử lý một tệp.

    - ``status``: ``REGISTERED`` (hợp lệ, có trong RAW) hoặc ``REJECTED`` (hỏng, kèm lý do).
    - ``created``: True nếu lần gọi này làm danh mục thay đổi (thêm dòng mới hoặc nâng
      REJECTED lên REGISTERED); False nếu chạy lại không đổi gì.
    - ``uploaded``: True nếu object S3 vừa được ghi (False: đã có sẵn cùng nội dung, hoặc REJECTED).
    """

    status: str
    raw_file_id: int
    created: bool
    uploaded: bool
    object_key: str
    checksum: str | None
    reject_reason: str | None = None
    info: LiteInfo | None = None


def oco2_day_from_name(file_name: str) -> date:
    """Ngày UTC ghi trong tên tệp OCO-2 Lite. Tên không đúng mẫu → ``ValueError``."""
    m = _OCO2_NAME.match(file_name)
    if not m:
        raise ValueError(f"không phải tên tệp OCO-2 Lite (oco2_LtCO2_YYMMDD_...): {file_name!r}")
    yy, mm, dd = (int(g) for g in m.groups())
    try:
        return date(2000 + yy, mm, dd)
    except ValueError:
        raise ValueError(f"ngày không hợp lệ trong tên tệp: {file_name!r}") from None


def ingest_local_file(
    path: str | Path,
    *,
    product: str = domain.OCO2_SHORT_NAME,
    version: str = domain.OCO2_VERSION,
    expected_checksum: str | None = None,
    engine=None,
    fs=None,
) -> IngestResult:
    """Kiểm tra, tải lên ``raw/oco2/<version>/YYYY/MM/DD/<tên>`` và đăng ký một tệp.

    Tệp hỏng **không** ném lỗi (trả về ``status="REJECTED"``) để vòng lặp qua nhiều tệp không
    bị chặn. Ngoại lệ chỉ dành cho lỗi không phải của dữ liệu: tên tệp sai mẫu (``ValueError``),
    tệp không tồn tại, hoặc cùng tên nhưng khác nội dung so với bản đã đăng ký
    (``FileExistsError``).

    Ngày trong đường dẫn lấy từ **tên tệp** (có sẵn cả khi tệp hỏng), và được đối chiếu với
    thời gian trong dữ liệu.
    """
    p = Path(path)
    day = oco2_day_from_name(p.name)
    key = paths.raw_oco2(version, day, p.name)
    ident = {
        "source": domain.OCO2_SOURCE,
        "product": product,
        "version": version,
        "file_name": p.name,
    }

    v = validate_lite(p, day=day, expected_checksum=expected_checksum)
    existing = get_raw_file(**ident, engine=engine)

    if not v.ok:
        if existing is None:
            reg = register_raw_file(
                **ident,
                object_key=key,
                size_bytes=v.size_bytes,
                checksum=v.checksum,
                status="REJECTED",
                reject_reason=v.reject_reason,
                engine=engine,
            )
            return IngestResult("REJECTED", reg.id, True, False, key, v.checksum, v.reject_reason)
        return IngestResult(
            "REJECTED", existing.id, False, False, existing.object_key, v.checksum, v.reject_reason
        )

    if existing is not None and existing.status == "REGISTERED" and existing.checksum != v.checksum:
        raise FileExistsError(
            f"{p.name} đã đăng ký với nội dung khác (checksum {str(existing.checksum)[:12]}… "
            f"so với {v.checksum[:12]}…); RAW bất biến, cần xem xét thủ công"
        )

    up = upload_file(p, key, checksum=v.checksum, fs=fs)
    info = v.info
    fields = {
        "object_key": key,
        "time_start": info.time_start,
        "time_end": info.time_end,
        "footprint": info.footprint,
        "size_bytes": v.size_bytes,
        "checksum": v.checksum,
        "engine": engine,
    }
    if existing is not None and existing.status == "REJECTED":
        replace_rejected_raw_file(**ident, **fields)
        return IngestResult(
            "REGISTERED", existing.id, True, up.transferred, key, v.checksum, info=info
        )
    reg = register_raw_file(**ident, **fields)
    return IngestResult(
        "REGISTERED", reg.id, reg.created, up.transferred, key, v.checksum, info=info
    )
