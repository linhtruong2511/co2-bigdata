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
- processing_runs: bảng **thêm ngoài thiết kế gốc** (quyết định 2026-12-06) để biết tệp RAW nào
  đã xử lý bằng tham số nào. Trạng thái xử lý chỉ nằm ở đây, không nằm ở `raw_files.status`.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from geoalchemy2 import Geometry
from sqlalchemy import (
    REAL,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Index,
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
RAW_FILE_STATUSES = ("REGISTERED", "REJECTED")
PROCESSING_STATUSES = ("OK", "ERROR")
PUBLISH_STATUSES = ("NOT_SELECTED", "PENDING", "PUBLISHED", "FAILED")
STATION_COORD_STATUSES = ("ok", "missing", "out_of_bounds")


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


class ProcessingRun(Base):
    """Lịch sử xử lý một tệp RAW (M4). **Chỉ thêm dòng**: mỗi lần xử lý một dòng, không ghi đè.

    - "Trạng thái hiện tại" của một tệp ở một `stage` = dòng mới nhất.
    - "Cần xử lý lại không" = chưa có dòng `OK` nào cùng `params_hash` (xem `co2.storage.runs`).
    - Cố ý không có khóa duy nhất theo `(raw_file_id, stage)`: chạy lại là thêm dòng mới.
    """

    __tablename__ = "processing_runs"
    __table_args__ = (
        CheckConstraint(_in("status", PROCESSING_STATUSES), name="ck_processing_runs_status"),
        CheckConstraint(
            "status <> 'ERROR' OR error IS NOT NULL", name="ck_processing_runs_error_message"
        ),
        Index("ix_processing_runs_file_stage_time", "raw_file_id", "stage", "processed_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    raw_file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("raw_files.id", name="fk_processing_runs_raw_file_id")
    )
    # Công đoạn xử lý, vd `grid`.
    stage: Mapped[str] = mapped_column(Text)
    # Dấu vân tay của tham số xử lý (AOI, lưới, ngưỡng QC...); không phủ thay đổi code.
    params_hash: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    n_total: Mapped[int | None] = mapped_column(Integer)
    n_aoi: Mapped[int | None] = mapped_column(Integer)
    n_qc: Mapped[int | None] = mapped_column(Integer)
    n_cells: Mapped[int | None] = mapped_column(Integer)
    elapsed_s: Mapped[float | None] = mapped_column(REAL)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Station(Base):
    """Danh mục trạm mặt đất (mục G). Một dòng = một trạm; khóa là `stationCode` của nguồn.

    Số đo **không** nằm ở đây mà ở Parquet (`processed/stations/measurements/...`). Bảng ở Postgres
    để giao diện sửa/tạo trạm được. `latitude/longitude/geom` chỉ có khi `coord_status = 'ok'`
    (tọa độ trong AOI); `has_measurements` do bước `process` đặt.
    """

    __tablename__ = "stations"
    __table_args__ = (
        CheckConstraint(_in("coord_status", STATION_COORD_STATUSES), name="ck_stations_coord_status"),
    )

    station_code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    province: Mapped[str | None] = mapped_column(Text)
    station_type: Mapped[str | None] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float | None] = mapped_column(Double)
    longitude: Mapped[float | None] = mapped_column(Double)
    geom: Mapped[Any | None] = mapped_column(Geometry("POINT", srid=4326))
    coord_status: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean)
    status_raw: Mapped[str | None] = mapped_column(Text)
    has_measurements: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class User(Base):
    """Tài khoản đăng nhập giao diện/API (U2a). **Một vai trò**: đăng nhập được là toàn quyền
    (quyết định 2026-12-06), nên cố ý không có cột vai trò; cần phân quyền sau này thì thêm cột
    bằng migration.

    `username` luôn lưu **chữ thường** (ràng buộc CHECK) nên khóa duy nhất cũng là duy nhất không
    phân biệt hoa thường; đổi lại không giữ được kiểu hoa/thường người dùng đã gõ. `password_hash`
    là chuỗi argon2id (không bao giờ trả ra API).
    """

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("username", name="uq_users_username"),
        CheckConstraint("username = lower(username)", name="ck_users_username_lower"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
