"""Mô hình bảng của CSDL nghiệp vụ `co2` (nguồn sự thật cho schema).

Alembic so sánh `Base.metadata` với CSDL để sinh migration (`alembic revision
--autogenerate`). Đổi schema = sửa file này rồi sinh migration, không sửa tay migration cũ.

Schema theo Bảng 10–12 của tài liệu thiết kế (đã bỏ TimescaleDB theo scope-mvp.md).
Khác thiết kế gốc, có chủ đích:
- raw_files: khóa duy nhất (source, product, version, file_name) để đăng ký idempotent.
- products: khóa duy nhất (product_type, time, model_name, model_version); thêm
  `created_at` để truy vết.
- Không có bảng `xco2_soundings`: sounding đã lọc chỉ lưu ở GeoParquet
  (`processed/soundings/...`, xem `paths.soundings_parquet`). Chạy lại ghi đè nguyên tệp nên
  idempotent mà không cần bảng; thêm bảng sau này chỉ là một migration mới.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from geoalchemy2 import Geometry
from sqlalchemy import (
    REAL,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Giá trị hợp lệ của cột trạng thái (dùng text + CHECK thay vì enum Postgres:
# thêm giá trị mới chỉ cần đổi CHECK, không phải ALTER TYPE).
RAW_FILE_STATUSES = ("REGISTERED", "REJECTED", "PROCESSED")
PUBLISH_STATUSES = ("NOT_SELECTED", "PENDING", "PUBLISHED", "FAILED")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Base(DeclarativeBase):
    pass


class RawFile(Base):
    """Danh mục tệp gốc (M1.5). Một dòng = một tệp trong bucket `raw`."""

    __tablename__ = "raw_files"
    __table_args__ = (
        UniqueConstraint("source", "product", "version", "file_name", name="uq_raw_files_key"),
        CheckConstraint(_in("status", RAW_FILE_STATUSES), name="ck_raw_files_status"),
        CheckConstraint(
            "time_end IS NULL OR time_start IS NULL OR time_end >= time_start",
            name="ck_raw_files_time_order",
        ),
        CheckConstraint(
            "status <> 'REJECTED' OR reject_reason IS NOT NULL", name="ck_raw_files_reject_reason"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(Text)
    product: Mapped[str] = mapped_column(Text)
    # Dạng chuẩn hóa `v11.2r` (co2.storage.paths.normalize_version).
    version: Mapped[str] = mapped_column(Text)
    file_name: Mapped[str] = mapped_column(Text)
    object_key: Mapped[str] = mapped_column(Text)
    time_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    time_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    footprint: Mapped[Any | None] = mapped_column(Geometry("POLYGON", srid=4326))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    checksum: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="REGISTERED", index=True)
    reject_reason: Mapped[str | None] = mapped_column(Text)
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Product(Base):
    """Danh mục sản phẩm bản đồ (M5.8). Một dòng = một COG trong bucket `products`."""

    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint(
            "product_type", "time", "model_name", "model_version", name="uq_products_key"
        ),
        CheckConstraint(_in("publish_status", PUBLISH_STATUSES), name="ck_products_publish_status"),
        CheckConstraint(
            "publish_status <> 'PUBLISHED' OR geonode_id IS NOT NULL",
            name="ck_products_published_has_geonode_id",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # xco2_daily, xco2_monthly, xco2_unc_daily, ...
    product_type: Mapped[str] = mapped_column(Text)
    # Ngày đại diện; bản đồ tháng dùng ngày đầu tháng.
    time: Mapped[date] = mapped_column(Date, index=True)
    resolution_deg: Mapped[float | None] = mapped_column(REAL)
    model_name: Mapped[str] = mapped_column(Text)
    model_version: Mapped[str] = mapped_column(Text)
    object_key: Mapped[str] = mapped_column(Text)
    bbox: Mapped[Any | None] = mapped_column(Geometry("POLYGON", srid=4326))
    stats: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    geonode_id: Mapped[int | None] = mapped_column(Integer)
    publish_status: Mapped[str] = mapped_column(
        Text, server_default=text("'NOT_SELECTED'"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
