"""M1.5 Raw Writer & Registrar: kiểm tra một tệp nguồn cục bộ, đưa vào RAW, đăng ký `raw_files`.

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

from dataclasses import dataclass
from pathlib import Path

from co2 import domain
from co2.ingestion.validator import LiteInfo, validator_for
from co2.storage import paths
from co2.storage.catalog import get_raw_file, register_raw_file, replace_rejected_raw_file
from co2.storage.raw_io import upload_file


def raw_key(source: str, version: str, day, file_name: str) -> str:
    """Đường dẫn RAW (``bucket/key``) của một tệp theo nguồn (xem ``storage.paths``)."""
    if domain.source_spec(source).is_sounding:
        return paths.raw_sounding(source, version, day, file_name)
    return paths.raw_era5_day(day, file_name)  # ERA5: không có version trong đường dẫn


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


def ingest_local_file(
    path: str | Path,
    *,
    source: str | None = None,
    product: str | None = None,
    version: str | None = None,
    expected_checksum: str | None = None,
    engine=None,
    fs=None,
) -> IngestResult:
    """Kiểm tra, tải lên ``raw/<source>/<version>/YYYY/MM/DD/<tên>`` và đăng ký một tệp.

    Hỗ trợ mọi nguồn trong ``domain.SOURCES`` (OCO-2, GOSAT-2, ACOS GOSAT, OCO-3, ERA5). Nếu không
    truyền ``source``/``product``/``version``, tự nhận diện từ tên tệp (tệp sounding; ERA5 phải
    truyền ``source="era5"``). Tệp hỏng **không** ném lỗi (trả về ``status="REJECTED"``) để vòng
    lặp qua nhiều tệp không bị chặn.
    """
    p = Path(path)
    src = source or domain.detect_sounding_source(p.name)
    spec = domain.source_spec(src)
    day = domain.source_day_from_name(src, p.name)
    ver = version or domain.source_version_from_name(src, p.name)
    prod = product or spec.product
    key = raw_key(src, ver, day, p.name)
    validator = validator_for(src)

    ident = {
        "source": src,
        "product": prod,
        "version": ver,
        "file_name": p.name,
    }

    v = validator(p, day=day, expected_checksum=expected_checksum)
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
