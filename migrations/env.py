"""Môi trường Alembic: kết nối từ `co2.storage` (biến môi trường), chỉ chạy online.

`target_metadata` là `co2.storage.models.Base.metadata`, nên dùng được autogenerate:
    alembic revision --autogenerate -m "mô tả"
Luôn đọc lại tệp sinh ra trước khi áp dụng (autogenerate không phát hiện hết mọi thay đổi).
"""

from __future__ import annotations

from logging.config import fileConfig
from pathlib import Path

from alembic import context
from geoalchemy2 import alembic_helpers
from sqlalchemy import Engine, inspect

from co2.storage.db import make_engine
from co2.storage.models import Base

try:  # python-dotenv là phụ thuộc dev; không có thì dùng biến môi trường sẵn có
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / "deploy" / ".env", override=False)
except ImportError:
    pass

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def _engine() -> Engine:
    # Test (hoặc script) có thể truyền sẵn Engine trỏ tới CSDL khác qua attributes.
    return config.attributes.get("engine") or make_engine()


def make_include_object(public_tables: set[str]):
    """Tạo `include_object` loại bảng của PostGIS khỏi vùng quản lý của Alembic.

    Image PostGIS có `spatial_ref_sys` (trong `public`) và các schema `tiger`, `topology`.
    `search_path` của CSDL chứa cả hai schema này nên Alembic reflect bảng của chúng với
    `schema=None` (không phân biệt được bằng `obj.schema`). Vì vậy chỉ nhận bảng thật sự nằm
    trong `public`; `alembic_helpers.include_object` loại thêm `spatial_ref_sys` và các bảng
    nội bộ của extension theo tên.

    Bảng của ta có trong DB mà đã bị xóa khỏi model vẫn được phát hiện và sinh `drop_table`.
    """

    def include_object(obj, name, type_, reflected, compare_to) -> bool:
        if type_ == "table" and reflected and name not in public_tables:
            return False
        return alembic_helpers.include_object(obj, name, type_, reflected, compare_to)

    return include_object


def run_migrations_online() -> None:
    engine = _engine()
    with engine.connect() as connection:
        public_tables = set(inspect(connection).get_table_names(schema="public"))
        # inspect() mở sẵn transaction (autobegin); đóng lại để Alembic tự quản lý commit.
        connection.rollback()
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            include_object=make_include_object(public_tables),
            compare_type=True,
            compare_server_default=True,
            # Hỗ trợ cột/chỉ mục không gian của GeoAlchemy2 khi sinh migration.
            process_revision_directives=alembic_helpers.writer,
            render_item=alembic_helpers.render_item,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("Chưa hỗ trợ chế độ offline (--sql); chạy với kết nối thật.")
run_migrations_online()