"""Quy ước đường dẫn object storage (architecture.md mục 6).

Mọi module (M1, M4, M5...) dựng đường dẫn qua các hàm ở đây, không tự ghép chuỗi.

- Hàm thuần: không I/O, không cần kết nối S3.
- Kết quả có dạng ``<bucket>/<key>`` (vd ``raw/oco2/v11.2r/2024/01/05/x.nc4``), dùng
  thẳng với ``fsspec``/``s3fs``. Chuỗi này cũng là giá trị cột ``object_key`` trong
  Postgres. Cần URL đầy đủ thì dùng :func:`to_url`.
"""

from __future__ import annotations

import re
from datetime import date

RAW = "raw"
PROCESSED = "processed"
PRODUCTS = "products"

# Một đoạn đường dẫn: chữ, số, '.', '_', '-' (chặn '/', '..', khoảng trắng).
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# Mã mô hình trong tên tệp sản phẩm: không có '_' (vì '_' là dấu phân tách trong tên tệp).
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*")


def _segment(value: str, what: str) -> str:
    if not isinstance(value, str) or not _SEGMENT.fullmatch(value) or ".." in value:
        raise ValueError(f"{what} không hợp lệ cho đường dẫn object: {value!r}")
    return value


def _model(value: str) -> str:
    if not isinstance(value, str) or not _MODEL.fullmatch(value) or ".." in value:
        raise ValueError(f"mã mô hình không hợp lệ (chỉ chữ, số, '.', '-'): {value!r}")
    return value


def normalize_version(value: str) -> str:
    """Chuẩn hóa phiên bản: chữ thường, luôn có tiền tố 'v' ('11.2r' và 'V11.2r' → 'v11.2r').

    Dùng cả cho đường dẫn S3 lẫn cột ``version`` trong Postgres (quyết định 2026-12-05:
    DB lưu dạng có 'v', khớp đường dẫn), nên khóa ``(source, product, version, file_name)``
    không bị trùng vì khác cách viết.
    """
    v = _segment(value, "version").lower()
    body = v.removeprefix("v")
    if not body:
        raise ValueError(f"version không hợp lệ: {value!r}")
    return f"v{body}"


def _ymd(d: date) -> str:
    return f"{d:%Y}/{d:%m}/{d:%d}"


def res_tag(resolution_deg: float) -> str:
    """Độ phân giải lưới → nhãn trong tên tệp: 0.1 → '0p1deg', 0.25 → '0p25deg', 1 → '1deg'."""
    if resolution_deg <= 0:
        raise ValueError(f"độ phân giải phải > 0, nhận được {resolution_deg!r}")
    return f"{resolution_deg:g}".replace(".", "p") + "deg"


# ---------------------------------------------------------------- RAW
def raw_sounding(source: str, version: str, day: date, file_name: str) -> str:
    """raw/<nguồn>/<version>/YYYY/MM/DD/<tên tệp gốc> (OCO-2, GOSAT-2, ACOS GOSAT, OCO-3)."""
    return (
        f"{RAW}/{_segment(source, 'source')}/{normalize_version(version)}/{_ymd(day)}/"
        f"{_segment(file_name, 'file_name')}"
    )


def raw_oco2(version: str, day: date, file_name: str) -> str:
    """raw/oco2/<version>/YYYY/MM/DD/<tên tệp gốc>"""
    return raw_sounding("oco2", version, day, file_name)


def raw_gosat2(version: str, day: date, file_name: str) -> str:
    """raw/gosat2/<version>/YYYY/MM/DD/<tên tệp gốc>"""
    return raw_sounding("gosat2", version, day, file_name)


def raw_acos(version: str, day: date, file_name: str) -> str:
    """raw/acos/<version>/YYYY/MM/DD/<tên tệp gốc>"""
    return raw_sounding("acos", version, day, file_name)


def raw_oco3(version: str, day: date, file_name: str) -> str:
    """raw/oco3/<version>/YYYY/MM/DD/<tên tệp gốc>"""
    return raw_sounding("oco3", version, day, file_name)


def raw_era5(day: date, variable: str) -> str:
    """raw/era5/YYYY/MM/DD/era5_<biến>.nc"""
    return f"{RAW}/era5/{_ymd(day)}/era5_{_segment(variable, 'variable')}.nc"


def raw_era5_day(day: date, file_name: str) -> str:
    """raw/era5/YYYY/MM/DD/<tên tệp ngày, vd era5_sl_YYYYMMDD.nc> (đủ biến, 24 giờ; không có version)"""
    return f"{RAW}/era5/{_ymd(day)}/{_segment(file_name, 'file_name')}"


def raw_station(batch_id: str, file_name: str) -> str:
    """raw/stations/<batch_id>/<tên tệp gốc>"""
    return f"{RAW}/stations/{_segment(batch_id, 'batch_id')}/{_segment(file_name, 'file_name')}"


# ---------------------------------------------------------------- PROCESSED
def grid_xco2_zarr(resolution_deg: float = 0.1, source: str = "oco2") -> str:
    """processed/grid/xco2_daily_<res>.zarr (oco2) hoặc processed/grid/<source>/xco2_daily_<res>.zarr."""
    tag = res_tag(resolution_deg)
    if source == "oco2":
        return f"{PROCESSED}/grid/xco2_daily_{tag}.zarr"
    return f"{PROCESSED}/grid/{_segment(source, 'source')}/xco2_daily_{tag}.zarr"


def grid_xco2_monthly_zarr(resolution_deg: float = 0.1, source: str = "oco2") -> str:
    """processed/grid/xco2_monthly_<res>.zarr (oco2) hoặc processed/grid/<source>/xco2_monthly_<res>.zarr."""
    tag = res_tag(resolution_deg)
    if source == "oco2":
        return f"{PROCESSED}/grid/xco2_monthly_{tag}.zarr"
    return f"{PROCESSED}/grid/{_segment(source, 'source')}/xco2_monthly_{tag}.zarr"


def grid_aux_zarr(resolution_deg: float = 0.1) -> str:
    """processed/grid/aux_daily_<độ phân giải>.zarr"""
    return f"{PROCESSED}/grid/aux_daily_{res_tag(resolution_deg)}.zarr"


def soundings_root() -> str:
    """processed/soundings (gốc của mọi phân vùng sounding; dùng để liệt kê)"""
    return f"{PROCESSED}/soundings"


def soundings_month_dir(source: str, year: int, month: int) -> str:
    """processed/soundings/source=<nguồn>/year=YYYY/month=MM (thư mục chứa các tệp ngày của tháng)"""
    if not 1 <= month <= 12:
        raise ValueError(f"month phải trong 1..12, nhận được {month!r}")
    return (
        f"{soundings_root()}/source={_segment(source, 'source')}/year={year:04d}/month={month:02d}"
    )


def soundings_parquet(source: str, day: date) -> str:
    """processed/soundings/source=<nguồn>/year=YYYY/month=MM/part-YYYYMMDD.parquet (một ngày một tệp)"""
    return f"{soundings_month_dir(source, day.year, day.month)}/part-{day:%Y%m%d}.parquet"


def stations_parquet() -> str:
    """processed/stations/stations.parquet"""
    return f"{PROCESSED}/stations/stations.parquet"


def station_measurements_parquet(part: int = 0) -> str:
    """processed/stations/measurements/part-<n>.parquet"""
    if part < 0:
        raise ValueError(f"part phải >= 0, nhận được {part!r}")
    return f"{PROCESSED}/stations/measurements/part-{part}.parquet"


def station_measurements_of(station_id: str) -> str:
    """processed/stations/measurements/station_id=<mã trạm>/part-0.parquet (mỗi trạm một tệp)"""
    return f"{PROCESSED}/stations/measurements/station_id={_segment(station_id, 'station_id')}/part-0.parquet"


def training_collocated_parquet(version: str = "v1", part: int = 0) -> str:
    """processed/training/collocated_<version>/part-<n>.parquet"""
    if part < 0:
        raise ValueError(f"part phải >= 0, nhận được {part!r}")
    return f"{PROCESSED}/training/collocated_{_segment(version, 'version')}/part-{part}.parquet"


# ---------------------------------------------------------------- PRODUCTS
def xco2_daily_cog(day: date, model: str) -> str:
    """products/xco2/daily/YYYY/MM/xco2_YYYYMMDD_m<mô hình>.tif"""
    return f"{PRODUCTS}/xco2/daily/{day:%Y}/{day:%m}/xco2_{day:%Y%m%d}_m{_model(model)}.tif"


def xco2_unc_daily_cog(day: date, model: str) -> str:
    """products/xco2/daily/YYYY/MM/xco2unc_YYYYMMDD_m<mô hình>.tif (độ bất định)"""
    return f"{PRODUCTS}/xco2/daily/{day:%Y}/{day:%m}/xco2unc_{day:%Y%m%d}_m{_model(model)}.tif"


def xco2_monthly_cog(year: int, month: int, model: str) -> str:
    """products/xco2/monthly/YYYY/xco2_YYYYMM_m<mô hình>.tif"""
    if not 1 <= month <= 12:
        raise ValueError(f"month phải trong 1..12, nhận được {month!r}")
    return f"{PRODUCTS}/xco2/monthly/{year:04d}/xco2_{year:04d}{month:02d}_m{_model(model)}.tif"


def xco2_unc_monthly_cog(year: int, month: int, model: str) -> str:
    """products/xco2/monthly/YYYY/xco2unc_YYYYMM_m<mô hình>.tif (độ bất định)"""
    if not 1 <= month <= 12:
        raise ValueError(f"month phải trong 1..12, nhận được {month!r}")
    return f"{PRODUCTS}/xco2/monthly/{year:04d}/xco2unc_{year:04d}{month:02d}_m{_model(model)}.tif"


# ---------------------------------------------------------------- tiện ích
def split_bucket(path: str) -> tuple[str, str]:
    """'raw/oco2/x' → ('raw', 'oco2/x')."""
    bucket, sep, key = path.partition("/")
    if not bucket or not sep or not key:
        raise ValueError(f"đường dẫn phải có dạng '<bucket>/<key>': {path!r}")
    return bucket, key


def to_url(path: str) -> str:
    """'raw/oco2/x' → 's3://raw/oco2/x' (dùng với Zarr, Dask, rasterio)."""
    split_bucket(path)
    return f"s3://{path}"
