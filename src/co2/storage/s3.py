"""Kết nối object storage qua S3 API (SeaweedFS).

Chỉ dùng giao thức S3 chuẩn, không gọi tính năng riêng của SeaweedFS, để đổi
sang Garage/Ceph/AWS chỉ cần đổi cấu hình. Trả về `fsspec` filesystem để Zarr,
Parquet, rasterio, Dask dùng chung một cách truy cập.
"""

from __future__ import annotations

from functools import lru_cache

import s3fs

from co2.storage.config import S3Settings, Settings

# Các bucket theo architecture.md mục 3 (do deploy/init-buckets.sh tạo).
BUCKETS = ("raw", "processed", "products", "models", "tmp")


def storage_options(settings: S3Settings | None = None) -> dict:
    """Tùy chọn kết nối S3 dạng `storage_options` của fsspec.

    Truyền cho các hàm nhận URL ``s3://...`` (xarray ``to_zarr``, geopandas, ...) để chúng
    tự tạo filesystem cùng cấu hình với :func:`make_filesystem`.
    """
    s = settings or Settings.from_env().s3
    return {
        "key": s.access_key,
        "secret": s.secret_key,
        "endpoint_url": s.endpoint_url,
        "client_kwargs": {"region_name": s.region},
        # SeaweedFS không có DNS kiểu <bucket>.host, bắt buộc path-style.
        "config_kwargs": {"s3": {"addressing_style": "path"}},
    }


def make_filesystem(settings: S3Settings | None = None) -> s3fs.S3FileSystem:
    """Tạo S3FileSystem mới (không dùng cache của fsspec giữa các lần gọi)."""
    return s3fs.S3FileSystem(**storage_options(settings), skip_instance_cache=True)


@lru_cache(maxsize=1)
def get_filesystem() -> s3fs.S3FileSystem:
    """Filesystem dùng chung của tiến trình (cấu hình lấy từ môi trường)."""
    return make_filesystem()


def check_s3(fs: s3fs.S3FileSystem | None = None) -> list[str]:
    """Kiểm tra kết nối; trả về danh sách bucket còn thiếu so với `BUCKETS`."""
    fs = fs or get_filesystem()
    existing = {name.rstrip("/").split("/")[-1] for name in fs.ls("", detail=False)}
    return [b for b in BUCKETS if b not in existing]
