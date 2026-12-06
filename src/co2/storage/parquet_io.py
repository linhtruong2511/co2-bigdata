"""Đọc/ghi GeoParquet trên S3 (sounding, bảng ghép, trạm đã chuẩn hóa: ``processed/...``).

- Ghi cả tệp một lần qua bộ nhớ rồi ``put`` lên S3: S3 thay thế object nguyên tử, nên chạy lại
  cùng một đường dẫn là ghi đè trọn vẹn (idempotent), không bao giờ để lại tệp dở dang.
- Đường dẫn là ``<bucket>/<key>`` (lấy từ :mod:`co2.storage.paths`).
- Bắt buộc có CRS, tránh ghi hình học không rõ hệ tọa độ.
"""

from __future__ import annotations

import io

import geopandas as gpd
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from co2.storage.s3 import get_filesystem

_SUFFIX = ".parquet"


def write_geoparquet(gdf: gpd.GeoDataFrame, path: str, *, compression: str = "zstd") -> int:
    """Ghi GeoDataFrame thành một tệp GeoParquet (ghi đè nếu đã có). Trả về số byte đã ghi."""
    if not isinstance(gdf, gpd.GeoDataFrame):
        raise TypeError(f"cần GeoDataFrame, nhận {type(gdf).__name__}")
    if gdf.crs is None:
        raise ValueError("GeoDataFrame chưa có CRS (vd gdf.set_crs(4326))")
    if not path.endswith(_SUFFIX):
        raise ValueError(f"đường dẫn phải kết thúc bằng {_SUFFIX}: {path!r}")

    buf = io.BytesIO()
    gdf.to_parquet(buf, compression=compression, index=False)
    data = buf.getvalue()
    get_filesystem().pipe_file(path, data)
    return len(data)


def read_geoparquet(path: str, *, columns: list[str] | None = None) -> gpd.GeoDataFrame:
    """Đọc một tệp GeoParquet. Có thể chỉ đọc một số cột (nhớ gồm cột hình học ``geometry``)."""
    fs = get_filesystem()
    fs.invalidate_cache(path)
    if not fs.exists(path):
        raise FileNotFoundError(path)
    with fs.open(path, "rb") as f:
        return gpd.read_parquet(f, columns=columns)


def read_geoparquet_dir(prefix: str, *, columns: list[str] | None = None) -> gpd.GeoDataFrame:
    """Đọc và gộp mọi tệp ``*.parquet`` dưới một thư mục (vd cả tháng ``.../month=01``).

    Cột phân vùng nằm trong đường dẫn (``source=``, ``year=``, ``month=``) **không** được thêm
    vào bảng; cần thì tự thêm sau. Không có tệp nào → ``FileNotFoundError``.
    """
    fs = get_filesystem()
    fs.invalidate_cache(prefix)
    files = sorted(p for p in fs.find(prefix) if p.endswith(_SUFFIX))
    if not files:
        raise FileNotFoundError(f"không có tệp {_SUFFIX} dưới {prefix}")
    parts = [read_geoparquet(p, columns=columns) for p in files]
    crs = {p.crs for p in parts}
    if len(crs) != 1:
        raise ValueError(f"các tệp dưới {prefix} có CRS khác nhau: {crs}")
    return gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=crs.pop())


def write_parquet(
    df: pd.DataFrame,
    path: str,
    *,
    compression: str = "zstd",
    metadata: dict[str, str] | None = None,
) -> int:
    """Ghi DataFrame thường (không hình học) thành một tệp Parquet, ghi đè nếu đã có.

    Cùng cách ghi nguyên tử như :func:`write_geoparquet`. ``metadata`` (chuỗi→chuỗi) được thêm
    vào metadata của tệp (đọc lại bằng :func:`read_parquet_metadata`). Trả về số byte đã ghi.
    """
    if not path.endswith(_SUFFIX):
        raise ValueError(f"đường dẫn phải kết thúc bằng {_SUFFIX}: {path!r}")
    buf = io.BytesIO()
    if metadata:
        table = pa.Table.from_pandas(df, preserve_index=False)
        extra = {k.encode(): v.encode() for k, v in metadata.items()}
        table = table.replace_schema_metadata({**(table.schema.metadata or {}), **extra})
        pq.write_table(table, buf, compression=compression)
    else:
        df.to_parquet(buf, compression=compression, index=False)
    data = buf.getvalue()
    get_filesystem().pipe_file(path, data)
    return len(data)


def read_parquet_metadata(path: str) -> dict[str, str] | None:
    """Metadata chuỗi của một tệp Parquet (chỉ đọc phần chân tệp); chưa có tệp → ``None``."""
    fs = get_filesystem()
    fs.invalidate_cache(path)
    if not fs.exists(path):
        return None
    with fs.open(path, "rb") as f:
        meta = pq.read_schema(f).metadata or {}
    return {k.decode(): v.decode() for k, v in meta.items()}


def read_parquet(path: str, *, columns: list[str] | None = None) -> pd.DataFrame:
    """Đọc một tệp Parquet thường; thiếu tệp → ``FileNotFoundError``."""
    fs = get_filesystem()
    fs.invalidate_cache(path)
    if not fs.exists(path):
        raise FileNotFoundError(path)
    with fs.open(path, "rb") as f:
        return pd.read_parquet(f, columns=columns)
