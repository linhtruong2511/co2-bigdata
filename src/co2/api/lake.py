"""Đọc sounding GeoParquet bằng DuckDB (U1.9): tạo kết nối đã cấu hình sẵn.

Chọn DuckDB + extension ``spatial`` (``ST_X``/``ST_Y`` lấy lat/lon từ cột ``geometry``) thay vì
thêm cột lat/lon vào Parquet: xem kết quả spike U1.7 ở ``docs/session.md``.

Quy ước:
- **Không tải extension lúc chạy.** ``autoinstall_known_extensions`` và ``autoload_known_extensions``
  bị tắt; ``open_connection`` chỉ ``LOAD`` nên thiếu extension thì báo lỗi rõ thay vì âm thầm tải
  từ mạng (lần đầu mất ~36 s và hỏng khi container không ra Internet). Cài sẵn bằng
  :func:`install_extensions` lúc build image.
- **Múi giờ phiên là UTC**: nếu không, DuckDB trả ``time`` theo múi giờ của máy (đã gặp Asia/Bangkok
  lệch 7 giờ).
- **Một kết nối DuckDB không an toàn khi nhiều luồng dùng chung.** Endpoint ``def`` chạy trong
  threadpool của FastAPI, nên mỗi request phải dùng ``con.cursor()`` (cùng CSDL, trạng thái và
  secret S3 riêng cho luồng đó), không dùng thẳng kết nối gốc.
"""

from __future__ import annotations

from urllib.parse import urlparse

import duckdb

from co2.storage.config import S3Settings

# Extension luôn cần (ST_X/ST_Y) và extension chỉ cần khi đọc S3.
_SPATIAL = "spatial"
_HTTPFS = "httpfs"
EXTENSIONS: tuple[str, ...] = (_HTTPFS, _SPATIAL)

_INSTALL_HINT = (
    'Cài sẵn bằng: python -c "from co2.api.lake import install_extensions; install_extensions()" '
    "(cần Internet một lần; trong Docker thì chạy ở bước build image)"
)


class LakeError(RuntimeError):
    """Không dựng được kết nối đọc dữ liệu (thiếu extension, cấu hình S3 sai)."""


def install_extensions() -> None:
    """Tải và cài các extension DuckDB vào thư mục người dùng (cần Internet). Chạy lúc build/cài
    đặt, **không** gọi lúc phục vụ request."""
    con = duckdb.connect(":memory:")
    try:
        for name in EXTENSIONS:
            con.execute(f"INSTALL {name}")
    finally:
        con.close()


def _sql_literal(value: str) -> str:
    """Chuỗi SQL trong dấu nháy đơn (``CREATE SECRET`` không nhận tham số ràng buộc)."""
    return "'" + value.replace("'", "''") + "'"


def _parse_endpoint(endpoint_url: str) -> tuple[str, bool]:
    """``http://host:port`` → (``host:port``, use_ssl). Đòi có scheme để không đoán nhầm."""
    u = urlparse(endpoint_url)
    if u.scheme not in ("http", "https") or not u.netloc or u.path not in ("", "/"):
        raise LakeError(
            "S3_ENDPOINT_URL phải dạng http(s)://host[:port] (không kèm đường dẫn), "
            f"nhận được {endpoint_url!r}"
        )
    return u.netloc, u.scheme == "https"


def _load(con: duckdb.DuckDBPyConnection, name: str) -> None:
    try:
        con.execute(f"LOAD {name}")
    except duckdb.Error as exc:
        raise LakeError(f"Không nạp được extension DuckDB '{name}'. {_INSTALL_HINT}") from exc


def open_connection(s3: S3Settings | None = None) -> duckdb.DuckDBPyConnection:
    """Kết nối DuckDB trong bộ nhớ, sẵn sàng đọc Parquet.

    ``s3=None``: chỉ đọc đường dẫn cục bộ (test). Có ``s3``: thêm một secret S3 trỏ vào object
    storage nội bộ (URL kiểu path, TLS theo scheme của endpoint). Thông tin xác thực không bao giờ
    xuất hiện trong thông báo lỗi.
    """
    endpoint = _parse_endpoint(s3.endpoint_url) if s3 is not None else None

    con = duckdb.connect(":memory:")
    try:
        con.execute("SET autoinstall_known_extensions = false")
        con.execute("SET autoload_known_extensions = false")
        con.execute("SET TimeZone = 'UTC'")
        _load(con, _SPATIAL)
        if s3 is not None and endpoint is not None:
            _load(con, _HTTPFS)
            host, use_ssl = endpoint
            con.execute(
                "CREATE SECRET co2_s3 ("
                f"TYPE s3, KEY_ID {_sql_literal(s3.access_key)}, "
                f"SECRET {_sql_literal(s3.secret_key)}, REGION {_sql_literal(s3.region)}, "
                f"ENDPOINT {_sql_literal(host)}, URL_STYLE 'path', "
                f"USE_SSL {'true' if use_ssl else 'false'})"
            )
    except BaseException:
        con.close()
        raise
    return con
