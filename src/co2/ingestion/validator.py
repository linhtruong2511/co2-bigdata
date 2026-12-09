"""M1.3 Validator: tệp Lite (OCO-2, OCO-3, ACOS), GOSAT-2 HDF5 và ERA5 NetCDF. Với Lite: mở được, đủ
6 biến bắt buộc, checksum, thông tin dẫn xuất.

Hàm :func:`validate_lite` **không ném lỗi vì dữ liệu hỏng**: tệp hỏng cho kết quả
``ok=False`` kèm ``reject_reason`` để người gọi ghi `REJECTED` mà không chặn tệp khác. Chỉ
lỗi lập trình (tệp không tồn tại) mới ném ngoại lệ.

Thông tin dẫn xuất (để ghi `raw_files`):
- ``time_start`` / ``time_end``: khoảng thời gian của **cả tệp** (UTC).
- ``footprint``: hình chữ nhật bao các sounding **nằm trong AOI**. Tệp Lite là toàn cầu (một
  ngày quỹ đạo) nên bao cả tệp luôn là cả thế giới, không dùng được để lọc theo không gian.
  Không có sounding nào trong AOI (quỹ đạo không qua Việt Nam, khoảng 1/6 số ngày) thì là None;
  tệp vẫn hợp lệ.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from shapely.geometry import Polygon, box

from co2.domain import AOI, ERA5_RANGES, ERA5_SHORT_VARS, GOSAT2_VARS, LITE_VARS
from co2.storage.raw_io import file_sha256

log = logging.getLogger(__name__)

_EPOCH_UNITS_PREFIX = "seconds since 1970-01-01"
# Khi mọi sounding trong AOI cùng một điểm/đường thẳng, nới hình chữ nhật để Polygon không suy biến.
_MIN_FOOTPRINT_SIDE_DEG = 0.01


@dataclass(frozen=True)
class LiteInfo:
    n_total: int
    n_aoi: int
    time_start: datetime
    time_end: datetime
    footprint: Polygon | None


@dataclass(frozen=True)
class Validation:
    """Kết quả kiểm tra. ``ok`` = hợp lệ; ngược lại có ``reject_reason`` (và ``info`` là None).

    ``checksum``/``size_bytes`` có cả khi tệp bị loại vì nội dung (chỉ None nếu tệp rỗng).
    """

    ok: bool
    checksum: str | None
    size_bytes: int
    reject_reason: str | None = None
    info: LiteInfo | None = None


class _RejectError(Exception):
    pass


def _text_attr(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if hasattr(value, "item"):  # numpy scalar/array 0-d hoặc 1 phần tử
        return _text_attr(value.item() if getattr(value, "size", 1) == 1 else value[0])
    return str(value)


def _open_and_check_1d(f, var_map: dict[str, str]) -> int:
    """Kiểm tra đủ biến 1 chiều cùng kích thước > 0 trong HDF5 đang mở; trả ``n_total``."""
    import h5py

    missing = [v for v in var_map.values() if not isinstance(f.get(v), h5py.Dataset)]
    if missing:
        raise _RejectError(f"thiếu biến: {missing}")
    shapes = {v: f[v].shape for v in var_map.values()}
    if len(set(shapes.values())) != 1 or len(next(iter(shapes.values()))) != 1:
        raise _RejectError(f"các biến không cùng kích thước 1 chiều: {shapes}")
    n_total = next(iter(shapes.values()))[0]
    if n_total == 0:
        raise _RejectError("tệp không có sounding nào")
    return n_total


def _check_day_overlap(time_start: datetime, time_end: datetime, day: date | None) -> None:
    if day is None:
        return
    # Chỉ cần giao nhau với ngày ghi trong tên: một số tệp thật bắt đầu 23:59:59 ngày trước.
    day_start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    if time_start >= day_start + timedelta(days=1) or time_end < day_start:
        raise _RejectError(
            f"thời gian dữ liệu ({time_start:%Y-%m-%d %H:%M} .. {time_end:%Y-%m-%d %H:%M} UTC) "
            f"không thuộc ngày {day} ghi trong tên tệp"
        )


def _aoi_footprint(lat, lon, aoi: tuple[float, float, float, float]) -> tuple[int, Polygon | None]:
    west, south, east, north = aoi
    in_aoi = (lon >= west) & (lon <= east) & (lat >= south) & (lat <= north)  # NaN → False
    n_aoi = int(in_aoi.sum())
    footprint = None
    if n_aoi:
        x0, x1 = float(lon[in_aoi].min()), float(lon[in_aoi].max())
        y0, y1 = float(lat[in_aoi].min()), float(lat[in_aoi].max())
        pad_x = max(0.0, (_MIN_FOOTPRINT_SIDE_DEG - (x1 - x0)) / 2)
        pad_y = max(0.0, (_MIN_FOOTPRINT_SIDE_DEG - (y1 - y0)) / 2)
        footprint = box(x0 - pad_x, y0 - pad_y, x1 + pad_x, y1 + pad_y)
    return n_aoi, footprint


def _inspect_lite(path: Path, day: date | None, aoi, var_map) -> LiteInfo:
    import h5py
    import numpy as np

    try:
        f = h5py.File(path, "r")
    except Exception as e:
        raise _RejectError(f"không mở được tệp: {type(e).__name__}: {e}") from e
    with f:
        n_total = _open_and_check_1d(f, var_map)
        time_ds = f[var_map["time"]]
        units = _text_attr(time_ds.attrs.get("units", ""))
        if not units.startswith(_EPOCH_UNITS_PREFIX):
            raise _RejectError(f"đơn vị thời gian không hỗ trợ: {units!r}")
        t = time_ds[:].astype("float64")
        lat = f[var_map["latitude"]][:].astype("float64")
        lon = f[var_map["longitude"]][:].astype("float64")

    valid_t = np.isfinite(t) & (t > 0)  # giá trị điền (fill value) là số âm hoặc NaN
    if not valid_t.any():
        raise _RejectError("không có mốc thời gian hợp lệ")
    time_start = datetime.fromtimestamp(float(t[valid_t].min()), UTC)
    time_end = datetime.fromtimestamp(float(t[valid_t].max()), UTC)
    _check_day_overlap(time_start, time_end, day)
    n_aoi, footprint = _aoi_footprint(lat, lon, aoi)
    return LiteInfo(n_total, n_aoi, time_start, time_end, footprint)


def _parse_iso_utc(raw) -> datetime | None:
    text = raw.decode("ascii", "ignore") if isinstance(raw, (bytes, bytearray)) else str(raw)
    text = text.strip().strip('"')
    if not text or text == "-":
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _inspect_gosat2(path: Path, day: date | None, aoi, var_map) -> LiteInfo:
    import h5py

    try:
        f = h5py.File(path, "r")
    except Exception as e:
        raise _RejectError(f"không mở được tệp: {type(e).__name__}: {e}") from e
    with f:
        n_total = _open_and_check_1d(f, var_map)
        raw_times = f[var_map["time"]][:]
        lat = f[var_map["latitude"]][:].astype("float64")
        lon = f[var_map["longitude"]][:].astype("float64")

    parsed = [dt for dt in (_parse_iso_utc(v) for v in raw_times) if dt is not None]
    if not parsed:
        raise _RejectError("không có mốc thời gian hợp lệ")
    time_start = min(parsed)
    time_end = max(parsed)
    _check_day_overlap(time_start, time_end, day)
    n_aoi, footprint = _aoi_footprint(lat, lon, aoi)
    return LiteInfo(n_total, n_aoi, time_start, time_end, footprint)


def _validate_with(path: str | Path, *, expected_checksum: str | None, inspector) -> Validation:
    p = Path(path)
    size = (
        p.stat().st_size
    )  # FileNotFoundError nếu không có: lỗi người gọi, không phải dữ liệu hỏng
    if size == 0:
        return Validation(False, None, 0, "tệp rỗng")

    checksum = file_sha256(p)
    if expected_checksum is not None and checksum != expected_checksum:
        return Validation(
            False,
            checksum,
            size,
            f"checksum không khớp (tải lỗi?): nhận {checksum[:12]}…, kỳ vọng {expected_checksum[:12]}…",
        )
    try:
        info = inspector(p)
    except _RejectError as e:
        return Validation(False, checksum, size, str(e))
    except Exception as e:  # noqa: BLE001 - tệp HDF5 hỏng giữa chừng: mọi lỗi đọc đều là REJECTED
        return Validation(False, checksum, size, f"không đọc được dữ liệu: {type(e).__name__}: {e}")
    return Validation(True, checksum, size, None, info)


def validate_lite(
    path: str | Path,
    *,
    day: date | None = None,
    expected_checksum: str | None = None,
    aoi: tuple[float, float, float, float] = AOI,
    var_map: dict[str, str] = LITE_VARS,
) -> Validation:
    """Kiểm tra một tệp OCO-2 Lite cục bộ.

    Các bước (dừng ở lỗi đầu tiên): tệp không rỗng → checksum SHA-256 (so với
    ``expected_checksum`` nếu có) → mở được bằng HDF5 → đủ 6 biến, cùng kích thước 1 chiều →
    đơn vị thời gian là epoch giây → (nếu có ``day``) dữ liệu giao với ngày đó.
    """
    return _validate_with(
        path,
        expected_checksum=expected_checksum,
        inspector=lambda p: _inspect_lite(p, day, aoi, var_map),
    )


def validate_gosat2(
    path: str | Path,
    *,
    day: date | None = None,
    expected_checksum: str | None = None,
    aoi: tuple[float, float, float, float] = AOI,
    var_map: dict[str, str] = GOSAT2_VARS,
) -> Validation:
    """Kiểm tra một tệp GOSAT-2 FTS-2 L2 HDF5 cục bộ."""
    return _validate_with(
        path,
        expected_checksum=expected_checksum,
        inspector=lambda p: _inspect_gosat2(p, day, aoi, var_map),
    )


ERA5_HOURS = 24


def _inspect_era5(path: Path, day: date | None, aoi) -> LiteInfo:
    """Tệp ERA5 một ngày: đủ biến, đủ 24 mốc giờ của đúng một ngày UTC, lưới phủ AOI, không biến
    nào toàn NaN. Giá trị ngoài khoảng hợp lý chỉ ghi cảnh báo (không loại tệp)."""
    import numpy as np
    import xarray as xr

    try:
        ds = xr.open_dataset(path, engine="h5netcdf").load()
    except Exception as e:
        raise _RejectError(f"không mở được tệp: {type(e).__name__}: {e}") from e
    with ds:
        if "expver" in ds.dims:  # lẫn ERA5 và ERA5T: mỗi thời điểm chỉ một bản có giá trị
            ds = ds.max("expver", skipna=True)
        missing = [v for v in ERA5_SHORT_VARS if v not in ds.data_vars]
        if missing:
            raise _RejectError(f"thiếu biến: {missing}")
        tname = "valid_time" if "valid_time" in ds.coords else "time"
        if tname not in ds.coords:
            raise _RejectError("không có trục thời gian (valid_time/time)")
        times = ds[tname].values
        if times.size != ERA5_HOURS:
            raise _RejectError(f"không đủ {ERA5_HOURS} mốc giờ (có {times.size})")
        hours = np.sort(times).astype("datetime64[h]")
        first_day = hours[0].astype("datetime64[D]")
        expected = first_day.astype("datetime64[h]") + np.arange(ERA5_HOURS).astype(
            "timedelta64[h]"
        )
        if not np.array_equal(hours, expected):
            raise _RejectError("24 mốc giờ không liên tục trong một ngày UTC")
        file_day = date.fromisoformat(str(first_day))
        if day is not None and file_day != day:
            raise _RejectError(f"dữ liệu của ngày {file_day}, tên tệp ghi ngày {day}")
        lat = (ds["latitude"] if "latitude" in ds.coords else ds["lat"]).values
        lon = (ds["longitude"] if "longitude" in ds.coords else ds["lon"]).values
        west, south, east, north = aoi
        if lat.min() > south + 1e-6 or lat.max() < north - 1e-6:
            raise _RejectError(f"lưới không phủ AOI theo vĩ độ: {lat.min()}..{lat.max()}")
        if lon.min() > west + 1e-6 or lon.max() < east - 1e-6:
            raise _RejectError(f"lưới không phủ AOI theo kinh độ: {lon.min()}..{lon.max()}")
        for v in ERA5_SHORT_VARS:
            a = ds[v].values.astype("float64")
            finite = np.isfinite(a)
            if not finite.any():
                raise _RejectError(f"biến {v} toàn NaN")
            lo, hi = float(a[finite].min()), float(a[finite].max())
            rng = ERA5_RANGES.get(v)
            if rng and (lo < rng[0] or hi > rng[1]):
                log.warning("%s: %s ngoài khoảng hợp lý %s: %.4g..%.4g", path.name, v, rng, lo, hi)
    start = datetime(file_day.year, file_day.month, file_day.day, tzinfo=UTC)
    return LiteInfo(
        n_total=int(times.size),
        n_aoi=int(lat.size * lon.size),
        time_start=start,
        time_end=start + timedelta(hours=ERA5_HOURS - 1),
        footprint=box(*aoi),  # lưới phủ trọn AOI (đã kiểm ở trên)
    )


def validate_era5(
    path: str | Path,
    *,
    day: date | None = None,
    expected_checksum: str | None = None,
    aoi: tuple[float, float, float, float] = AOI,
) -> Validation:
    """Kiểm tra một tệp ERA5 single-levels của một ngày (``era5_sl_YYYYMMDD.nc``).

    ``info.n_total`` = số mốc giờ (24), ``n_aoi`` = số ô lưới ERA5, ``time_start``/``time_end`` = giờ
    đầu/cuối của ngày (UTC), ``footprint`` = AOI.
    """
    return _validate_with(
        path,
        expected_checksum=expected_checksum,
        inspector=lambda p: _inspect_era5(p, day, aoi),
    )


#: Hàm kiểm tra theo ``SourceSpec.validator``.
VALIDATORS = {"lite": validate_lite, "gosat2": validate_gosat2, "era5": validate_era5}


def validator_for(source: str):
    """Hàm ``validate_*(path, *, day, expected_checksum)`` của ``source`` (tra ``SourceSpec``)."""
    from co2 import domain

    name = domain.source_spec(source).validator
    try:
        return VALIDATORS[name]
    except KeyError:
        raise ValueError(f"nguồn không hỗ trợ: {source!r} (chưa có validator {name!r})") from None
