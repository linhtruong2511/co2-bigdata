"""Ghi vào danh mục `raw_files` và `products` theo kiểu idempotent (`INSERT ... ON CONFLICT`).

Chạy lại cùng tham số không sinh bản ghi trùng (nguyên tắc 5 của kiến trúc); chạy đồng thời
hai lần cũng an toàn vì chống trùng do ràng buộc duy nhất của CSDL, không do "kiểm tra rồi mới
chèn" ở phía Python.

Hai bảng có ngữ nghĩa khi trùng khóa khác nhau, có chủ đích:
- `raw_files`: dữ liệu gốc bất biến → trùng khóa thì **giữ nguyên** bản ghi cũ.
- `products`: chạy lại pipeline sinh lại bản đồ → trùng khóa thì **cập nhật** đường dẫn, bbox,
  thống kê; **giữ nguyên** `publish_status`, `geonode_id`, `created_at` (lần chạy lại không được
  làm mất trạng thái đã publish).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from geoalchemy2.shape import from_shape
from shapely.geometry.base import BaseGeometry
from sqlalchemy import Engine, func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert

from co2.storage import paths
from co2.storage.db import get_engine
from co2.storage.models import Product, RawFile

_SRID = 4326


@dataclass(frozen=True)
class Registered:
    """Kết quả ghi: `id` của dòng và `created` (True nếu vừa chèn mới, False nếu đã có)."""

    id: int
    created: bool


@dataclass(frozen=True)
class RawFileRecord:
    """Một dòng `raw_files` (không kèm `footprint` cho nhẹ; cần thì truy vấn riêng)."""

    id: int
    source: str
    product: str
    version: str
    file_name: str
    object_key: str
    time_start: datetime | None
    time_end: datetime | None
    size_bytes: int | None
    checksum: str | None
    status: str
    reject_reason: str | None
    ingested_at: datetime


def _geom(shape: BaseGeometry | None):
    return None if shape is None else from_shape(shape, srid=_SRID)


def register_raw_file(
    *,
    source: str,
    product: str,
    version: str,
    file_name: str,
    object_key: str,
    time_start: datetime | None = None,
    time_end: datetime | None = None,
    footprint: BaseGeometry | None = None,
    size_bytes: int | None = None,
    checksum: str | None = None,
    status: str = "REGISTERED",
    reject_reason: str | None = None,
    engine: Engine | None = None,
) -> Registered:
    """Đăng ký một tệp gốc; đã có cùng `(source, product, version, file_name)` thì giữ bản cũ.

    `version` được chuẩn hóa về dạng `v11.2r` (`paths.normalize_version`) nên `11.2r` và `V11.2r`
    là cùng một khóa. `footprint` là Polygon theo EPSG:4326.
    """
    values = {
        "source": source,
        "product": product,
        "version": paths.normalize_version(version),
        "file_name": file_name,
        "object_key": object_key,
        "time_start": time_start,
        "time_end": time_end,
        "footprint": _geom(footprint),
        "size_bytes": size_bytes,
        "checksum": checksum,
        "status": status,
        "reject_reason": reject_reason,
    }
    key = ("source", "product", "version", "file_name")
    stmt = (
        insert(RawFile)
        .values(**values)
        .on_conflict_do_nothing(index_elements=key)
        .returning(RawFile.id)
    )
    with (engine or get_engine()).begin() as conn:
        new_id = conn.execute(stmt).scalar_one_or_none()
        if new_id is not None:
            return Registered(new_id, True)
        # Trùng khóa nên DO NOTHING không trả dòng nào → đọc id của dòng đã có.
        existing = conn.execute(
            select(RawFile.id).where(*(getattr(RawFile, k) == values[k] for k in key))
        ).scalar_one()
        return Registered(existing, False)


def upsert_product(
    *,
    product_type: str,
    time: date,
    model_name: str,
    model_version: str,
    object_key: str,
    resolution_deg: float | None = None,
    bbox: BaseGeometry | None = None,
    stats: dict[str, Any] | None = None,
    engine: Engine | None = None,
) -> Registered:
    """Ghi sản phẩm; trùng `(product_type, time, model_name, model_version)` thì cập nhật.

    Chỉ ghi đè các cột do pipeline sinh ra (`object_key`, `resolution_deg`, `bbox`, `stats`).
    Trạng thái publish (`publish_status`, `geonode_id`) do M7 quản lý nên không bị đụng tới.
    """
    values = {
        "product_type": product_type,
        "time": time,
        "model_name": model_name,
        "model_version": model_version,
        "object_key": object_key,
        "resolution_deg": resolution_deg,
        "bbox": _geom(bbox),
        "stats": stats,
    }
    ins = insert(Product).values(**values)
    stmt = ins.on_conflict_do_update(
        constraint="uq_products_key",
        set_={c: ins.excluded[c] for c in ("object_key", "resolution_deg", "bbox", "stats")},
    ).returning(Product.id, literal_column("(xmax = 0)").label("created"))
    with (engine or get_engine()).begin() as conn:
        row = conn.execute(stmt).one()
    return Registered(row.id, row.created)


_RECORD_COLUMNS = [c for c in RawFile.__table__.columns if c.name != "footprint"]


def get_raw_file(
    *, source: str, product: str, version: str, file_name: str, engine: Engine | None = None
) -> RawFileRecord | None:
    """Tìm một tệp gốc theo khóa duy nhất `(source, product, version, file_name)`; không có → None."""
    stmt = select(*_RECORD_COLUMNS).where(
        RawFile.source == source,
        RawFile.product == product,
        RawFile.version == paths.normalize_version(version),
        RawFile.file_name == file_name,
    )
    with (engine or get_engine()).connect() as conn:
        row = conn.execute(stmt).one_or_none()
    return None if row is None else RawFileRecord(**row._mapping)


def replace_rejected_raw_file(
    *,
    source: str,
    product: str,
    version: str,
    file_name: str,
    object_key: str,
    time_start: datetime | None = None,
    time_end: datetime | None = None,
    footprint: BaseGeometry | None = None,
    size_bytes: int | None = None,
    checksum: str | None = None,
    engine: Engine | None = None,
) -> bool:
    """Chuyển bản ghi `REJECTED` thành `REGISTERED` với nội dung mới (tải lại tệp đã sửa).

    Chỉ tác động lên dòng đang `REJECTED`; dòng `REGISTERED` không bao giờ bị ghi đè (RAW bất
    biến). Trả về True nếu đã cập nhật. Cần vì `register_raw_file` giữ bản cũ khi trùng khóa,
    nên một lần tải hỏng sẽ chặn vĩnh viễn tệp đó nếu không có đường thoát này.
    """
    stmt = (
        update(RawFile)
        .where(
            RawFile.source == source,
            RawFile.product == product,
            RawFile.version == paths.normalize_version(version),
            RawFile.file_name == file_name,
            RawFile.status == "REJECTED",
        )
        .values(
            object_key=object_key,
            time_start=time_start,
            time_end=time_end,
            footprint=_geom(footprint),
            size_bytes=size_bytes,
            checksum=checksum,
            status="REGISTERED",
            reject_reason=None,
            ingested_at=func.now(),
        )
    )
    with (engine or get_engine()).begin() as conn:
        return conn.execute(stmt).rowcount == 1


def list_raw_files(
    *,
    source: str | None = None,
    product: str | None = None,
    version: str | None = None,
    start: date | None = None,
    end: date | None = None,
    status: str | None = None,
    engine: Engine | None = None,
) -> list[RawFileRecord]:
    """Liệt kê tệp gốc theo bộ lọc tùy chọn; không truyền bộ lọc nào thì trả về tất cả.

    - `version` được chuẩn hóa (`11.3r` và `v11.3r` như nhau).
    - `start`/`end` là ngày UTC, **gồm cả hai đầu**; lấy tệp có khoảng `[time_start, time_end]`
      giao với khoảng đó. Tệp thiếu `time_start`/`time_end` (vd tệp REJECTED chưa đọc được) bị
      loại khi có lọc ngày. Chỉ truyền `start` hoặc chỉ `end` đều được.
    - Thứ tự: `time_start`, rồi `file_name` (ổn định giữa các lần gọi).
    """
    conds = []
    if source is not None:
        conds.append(RawFile.source == source)
    if product is not None:
        conds.append(RawFile.product == product)
    if version is not None:
        conds.append(RawFile.version == paths.normalize_version(version))
    if status is not None:
        conds.append(RawFile.status == status)
    if start is not None:
        conds.append(RawFile.time_end >= datetime.combine(start, time.min, UTC))
    if end is not None:
        conds.append(RawFile.time_start < datetime.combine(end + timedelta(days=1), time.min, UTC))

    stmt = select(*_RECORD_COLUMNS).where(*conds).order_by(RawFile.time_start, RawFile.file_name)
    with (engine or get_engine()).connect() as conn:
        return [RawFileRecord(**row._mapping) for row in conn.execute(stmt)]
