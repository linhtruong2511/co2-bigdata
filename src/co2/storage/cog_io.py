"""Đọc/ghi bản đồ COG (Cloud Optimized GeoTIFF) trên S3 (``products/...``, M5.7).

Đầu vào/đầu ra là ``xarray.DataArray`` 2 chiều ``(lat, lon)`` với tọa độ là **tâm ô**, cùng quy ước
với lưới Zarr (:mod:`co2.storage.zarr_io`, lat tăng dần). Tệp GeoTIFF thì hàng đầu là phía bắc;
hai hàm tự lật cho khớp, nên ``read_cog(write_cog(x))`` trả về đúng ``x``.

Ghi ra tệp tạm trên đĩa rồi ``put`` lên S3: COG cần ghi lại ngẫu nhiên khi dựng ô và overview,
không hợp với ghi thẳng vào object storage.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from pathlib import Path

import numpy as np
import rasterio
import xarray as xr
from rasterio.io import MemoryFile
from rasterio.transform import Affine, from_origin

from co2.storage.s3 import get_filesystem

_SUFFIX = ".tif"


def _use_bundled_geo_data() -> None:
    """Ưu tiên dữ liệu PROJ/GDAL đi kèm bản rasterio đang cài, bỏ qua biến môi trường của máy.

    Trình cài PostgreSQL/PostGIS trên Windows đặt ``PROJ_LIB`` và ``GDAL_DATA`` ở cấp hệ thống,
    trỏ vào bản PROJ cũ hơn → rasterio báo ``CRSError: EPSG code is unknown`` khi ghi CRS.
    Wheel rasterio luôn kèm dữ liệu đúng phiên bản; nếu không có (vd bản conda) thì giữ nguyên.
    Chỉ đổi biến của tiến trình này, không đụng cấu hình hệ thống.
    """
    base = Path(rasterio.__file__).parent
    proj, gdal = base / "proj_data", base / "gdal_data"
    if (proj / "proj.db").is_file():
        os.environ["PROJ_LIB"] = os.environ["PROJ_DATA"] = str(proj)
    if gdal.is_dir():
        os.environ["GDAL_DATA"] = str(gdal)


_use_bundled_geo_data()


def _spacing(values: np.ndarray, name: str) -> float:
    """Bước lưới đều (có dấu). Lưới không đều hoặc < 2 điểm → ValueError."""
    if values.ndim != 1 or len(values) < 2:
        raise ValueError(f"trục {name} cần ít nhất 2 điểm")
    steps = np.diff(values)
    if not np.allclose(steps, steps[0], rtol=1e-6, atol=0):
        raise ValueError(f"trục {name} không đều, không thể ghi thành raster")
    return float(steps[0])


def write_cog(
    path: str,
    da: xr.DataArray,
    *,
    crs: str = "EPSG:4326",
    nodata: float | None = np.nan,
    tags: Mapping[str, str] | None = None,
    blocksize: int = 512,
    compress: str = "DEFLATE",
    overview_resampling: str = "AVERAGE",
) -> int:
    """Ghi DataArray ``(lat, lon)`` thành COG (ghi đè nếu đã có). Trả về số byte đã ghi.

    ``tags``: thuộc tính truy vết (mô hình, phiên bản, ngày...) lưu trong tệp, giá trị là chuỗi.
    ``nodata``: mặc định NaN cho số thực; kiểu nguyên thì truyền giá trị cụ thể hoặc ``None``.
    """
    if not path.endswith(_SUFFIX):
        raise ValueError(f"đường dẫn phải kết thúc bằng {_SUFFIX}: {path!r}")
    if da.dims != ("lat", "lon"):
        raise ValueError(f"cần DataArray có dims ('lat', 'lon'), nhận {da.dims}")

    lat = da["lat"].values.astype("float64")
    lon = da["lon"].values.astype("float64")
    dlat, dlon = _spacing(lat, "lat"), _spacing(lon, "lon")
    if dlon <= 0:
        raise ValueError("lon phải tăng dần")

    values = da.values
    if values.dtype.kind not in "fiu":
        raise ValueError(f"chỉ hỗ trợ số thực/số nguyên, nhận {values.dtype}")
    if values.dtype.kind != "f" and nodata is not None and np.isnan(nodata):
        nodata = None  # NaN không biểu diễn được trong kiểu nguyên

    if dlat > 0:  # lat tăng dần (quy ước lưới) → lật để hàng đầu là phía bắc
        values = values[::-1]
        north, ysize = lat[-1] + dlat / 2, dlat
    else:
        north, ysize = lat[0] - dlat / 2, -dlat
    transform = from_origin(lon[0] - dlon / 2, north, dlon, ysize)

    options = {
        "driver": "COG",
        "height": values.shape[0],
        "width": values.shape[1],
        "count": 1,
        "dtype": values.dtype,
        "crs": crs,
        "transform": transform,
        "nodata": nodata,
        "BLOCKSIZE": blocksize,
        "COMPRESS": compress,
        "PREDICTOR": "YES",  # tự chọn 2 (nguyên) hoặc 3 (thực): nén DEFLATE tốt hơn nhiều
        "OVERVIEW_RESAMPLING": overview_resampling,
    }
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / "out.tif"
        with rasterio.open(local, "w", **options) as dst:
            dst.write(np.ascontiguousarray(values), 1)
            if tags:
                dst.update_tags(**{k: str(v) for k, v in tags.items()})
        data = local.read_bytes()
    get_filesystem().pipe_file(path, data)
    return len(data)


def read_cog(path: str) -> xr.DataArray:
    """Đọc COG thành DataArray ``(lat, lon)``, lat tăng dần. CRS, nodata, tags nằm trong ``attrs``.

    Đọc cả tệp vào bộ nhớ (bản đồ Việt Nam nhỏ). Phục vụ tile thì để TiTiler đọc COG trực tiếp.
    """
    fs = get_filesystem()
    fs.invalidate_cache(path)
    if not fs.exists(path):
        raise FileNotFoundError(path)
    with MemoryFile(fs.cat_file(path)) as mem, mem.open() as src:
        arr = src.read(1)
        t: Affine = src.transform
        attrs = {"crs": src.crs.to_string(), "nodata": src.nodata, **src.tags()}
        height, width = src.height, src.width
    lon = t.c + (np.arange(width) + 0.5) * t.a
    lat = t.f + (np.arange(height) + 0.5) * t.e  # t.e < 0: giảm dần từ phía bắc
    return xr.DataArray(
        arr[::-1],
        dims=("lat", "lon"),
        coords={"lat": lat[::-1], "lon": lon},
        attrs=attrs,
    )
