"""Đọc/ghi lưới ngày dạng Zarr trên S3 (``processed/grid/*.zarr``, architecture.md mục 3, M4.8).

Mô hình: **tạo trước** toàn bộ trục thời gian (chỉ ghi metadata, chưa có dữ liệu), rồi ghi từng
ngày theo ``region``. Mỗi ngày là một chunk riêng (chunk time = 1), nên:

- chạy lại cùng một ngày chỉ ghi đè đúng ngày đó (idempotent);
- nhiều ngày ghi song song (Dask) không đụng nhau.

Ô chưa ghi đọc ra ``NaN`` (biến số thực) hoặc ``0`` (biến số nguyên, vd ``n_obs``).
Đường dẫn là ``<bucket>/<key>`` (lấy từ :mod:`co2.storage.paths`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date

import dask.array as da
import numpy as np
import pandas as pd
import xarray as xr

from co2.storage.paths import to_url
from co2.storage.s3 import get_filesystem, storage_options

GRID_DIMS = ("time", "lat", "lon")


def store_exists(path: str) -> bool:
    """Store Zarr đã có trên S3 chưa (nhận cả định dạng v2 lẫn v3)."""
    fs = get_filesystem()
    fs.invalidate_cache()  # tránh đọc danh sách thư mục cũ do s3fs cache
    return any(fs.exists(f"{path}/{marker}") for marker in ("zarr.json", ".zgroup"))


def open_grid(path: str) -> xr.Dataset:
    """Mở store (lazy, chưa đọc dữ liệu). Nhớ ``close()`` khi xong."""
    return xr.open_zarr(to_url(path), consolidated=False, storage_options=storage_options())


def create_grid_store(
    path: str,
    *,
    time: Sequence | pd.DatetimeIndex,
    lat: Sequence[float],
    lon: Sequence[float],
    variables: Mapping[str, str | np.dtype],
    attrs: Mapping | None = None,
    var_attrs: Mapping[str, Mapping] | None = None,
    chunk_yx: tuple[int, int] = (256, 256),
) -> bool:
    """Tạo store rỗng với trục thời gian/lưới cố định. Trả về True nếu mới tạo.

    Nếu store đã có thì **không ghi đè**: chỉ kiểm tra khớp trục và biến, rồi trả về False
    (gọi lại an toàn). Khác trục hoặc khác biến → ``ValueError``.

    ``variables``: ``{tên: dtype}``; số thực mặc định ``NaN``, số nguyên mặc định ``0``.
    ``attrs``: thuộc tính truy vết (nguồn, phiên bản, tham số...), phải ghi được dạng JSON.
    """
    time = pd.DatetimeIndex(time)
    lat = np.asarray(lat, dtype="float64")
    lon = np.asarray(lon, dtype="float64")
    if not len(time) or not len(lat) or not len(lon):
        raise ValueError("time, lat, lon không được rỗng")
    if not (time.is_unique and time.is_monotonic_increasing):
        raise ValueError("time phải tăng dần, không trùng")
    if not (time == time.normalize()).all():
        raise ValueError("time phải là các ngày (00:00), lưới là lưới theo ngày")
    if not variables:
        raise ValueError("cần ít nhất một biến")
    dtypes = {name: np.dtype(dt) for name, dt in variables.items()}
    for name, dt in dtypes.items():
        if dt.kind not in "fiu":
            raise ValueError(f"biến {name!r}: chỉ hỗ trợ số thực/số nguyên, nhận {dt}")

    if store_exists(path):
        _check_matches(path, time, lat, lon, dtypes)
        return False

    shape = (len(time), len(lat), len(lon))
    chunks = (1, min(chunk_yx[0], len(lat)), min(chunk_yx[1], len(lon)))
    var_attrs = var_attrs or {}
    data_vars = {
        name: (
            GRID_DIMS,
            # Mảng dask chưa tính → compute=False chỉ ghi metadata, không tốn RAM/ghi chunk.
            da.full(shape, np.nan if dt.kind == "f" else 0, dtype=dt, chunks=chunks),
            dict(var_attrs.get(name, {})),
        )
        for name, dt in dtypes.items()
    }
    ds = xr.Dataset(
        data_vars, coords={"time": time, "lat": lat, "lon": lon}, attrs=dict(attrs or {})
    )
    # mode="w-": lỗi nếu store đã tồn tại (phòng hai tiến trình cùng tạo).
    ds.to_zarr(
        to_url(path),
        mode="w-",
        compute=False,
        consolidated=False,
        storage_options=storage_options(),
    )
    return True


def _check_matches(path: str, time, lat, lon, dtypes: Mapping[str, np.dtype]) -> None:
    ds = open_grid(path)
    try:
        if not ds.indexes["time"].equals(time):
            raise ValueError(f"{path}: trục time khác store hiện có")
        for name, want in (("lat", lat), ("lon", lon)):
            got = ds[name].values
            if got.shape != want.shape or not np.allclose(got, want):
                raise ValueError(f"{path}: trục {name} khác store hiện có")
        if set(ds.data_vars) != set(dtypes):
            raise ValueError(
                f"{path}: biến khác store hiện có ({sorted(ds.data_vars)} ≠ {sorted(dtypes)})"
            )
        for name, dt in dtypes.items():
            if ds[name].dtype != dt:
                raise ValueError(f"{path}: biến {name!r} có dtype {ds[name].dtype}, cần {dt}")
    finally:
        ds.close()


def write_grid_day(path: str, day: date, data: Mapping[str, np.ndarray]) -> None:
    """Ghi (hoặc ghi đè) đúng một ngày. Chạy lại không ảnh hưởng ngày khác.

    ``data``: ``{tên biến: mảng (lat, lon)}``; có thể chỉ gồm một phần số biến của store.
    """
    if not data:
        raise ValueError("data rỗng")
    ds = open_grid(path)
    try:
        index = ds.indexes["time"]
        stamp = pd.Timestamp(day)
        if stamp not in index:
            raise ValueError(f"{day} nằm ngoài trục thời gian {index[0]:%F}..{index[-1]:%F}")
        i = int(index.get_loc(stamp))
        shape = (ds.sizes["lat"], ds.sizes["lon"])
        arrays = {}
        for name, values in data.items():
            if name not in ds.data_vars:
                raise ValueError(f"biến {name!r} không có trong {path}")
            arr = np.asarray(values)
            if arr.shape != shape:
                raise ValueError(f"biến {name!r}: shape {arr.shape}, cần {shape} (lat, lon)")
            # same_kind: cho float64→float32, chặn float→int (mất dữ liệu âm thầm).
            arrays[name] = arr.astype(ds[name].dtype, casting="same_kind", copy=False)
    finally:
        ds.close()

    out = xr.Dataset({name: (GRID_DIMS, arr[None]) for name, arr in arrays.items()})
    out.to_zarr(
        to_url(path),
        region={"time": slice(i, i + 1)},
        consolidated=False,
        storage_options=storage_options(),
    )
