"""Hằng số miền bài toán dùng chung cho các module (AOI, lưới, trục thời gian, biến Lite).

Khác với ``co2.storage.config`` (cấu hình kết nối, đọc từ biến môi trường): đây là các giá trị
cố định của bài toán. ``co2.ingestion`` và ``co2.processing`` cùng import từ đây, **không
import lẫn nhau** (các module giao tiếp qua dữ liệu, xem architecture.md mục 7).

Hàm thuần, không I/O. Chỉ chứa phần của OCO-2; ERA5, trạm, GOSAT-2 chưa làm (xem task_checklist).
"""

from __future__ import annotations

import re
from datetime import date

# AOI Việt Nam + vùng đệm: (west, south, east, north), độ, EPSG:4326.
AOI: tuple[float, float, float, float] = (100.0, 5.0, 118.0, 25.0)

# Độ phân giải lưới mặc định (độ). Với AOI trên cho lưới (n_lat, n_lon) = (200, 180).
GRID_RES_DEG: float = 0.1

# Trục thời gian cố định của Zarr lưới ngày. Chunk chỉ tồn tại ở ngày đã ghi nên
# trục dài không tốn dung lượng.
TIME_START: date = date(2014, 9, 1)
TIME_END: date = date(2030, 12, 31)

# Sản phẩm OCO-2 Lite mặc định (khóa `source, product, version` của raw_files).
OCO2_SOURCE = "oco2"
OCO2_SHORT_NAME = "OCO2_L2_Lite_FP"
OCO2_VERSION = "11.3r"
OCO2_CONCEPT_ID = "C4203038017-GES_DISC"

# Sản phẩm GOSAT-2 FTS-2 SWIR Level 2 Full-Physics
GOSAT2_SOURCE = "gosat2"
GOSAT2_PRODUCT = "GOSAT2_FTS_L2_SWFP"
GOSAT2_VARS: dict[str, str] = {
    "xco2": "RetrievalResult/xco2",
    "xco2_uncertainty": "RetrievalResult/xco2_uncert",
    "xco2_quality_flag": "RetrievalResult/xco2_quality_flag",
    "latitude": "SoundingGeometry/latitude",
    "longitude": "SoundingGeometry/longitude",
    "time": "SoundingAttribute/observationTime",
}
GOSAT2_SOUNDING_ID_VAR = "SoundingAttribute/soundingUniqueID"

# 6 biến bắt buộc của sản phẩm Lite: tên chuẩn -> tên trong tệp.
LITE_VARS: dict[str, str] = {
    "xco2": "xco2",
    "xco2_uncertainty": "xco2_uncertainty",
    "xco2_quality_flag": "xco2_quality_flag",
    "latitude": "latitude",
    "longitude": "longitude",
    "time": "time",
}

# oco2_LtCO2_260101_B11300Ar_260529211516s.nc4 → ngày 2026-01-01 (ngày UTC của dữ liệu)
_OCO2_NAME = re.compile(r"^oco2_LtCO2_(\d{2})(\d{2})(\d{2})_")
_OCO2_BUILD = re.compile(r"^oco2_LtCO2_\d{6}_B(\d{2})(\d)\d+[A-Za-z]*_")
_GOSAT2_NAME = re.compile(r"^GOSAT2TFTS2(\d{4})(\d{2})(\d{2})_02SWFPV(\d{4})\d+\.h5$")


def oco2_day_from_name(file_name: str) -> date:
    """Ngày UTC ghi trong tên tệp OCO-2 Lite. Tên không đúng mẫu → ``ValueError``.

    Là nguồn duy nhất của "ngày của tệp" cho cả M1 (đường dẫn RAW) và M4 (chọn tệp theo ngày).
    """
    m = _OCO2_NAME.match(file_name)
    if not m:
        raise ValueError(f"không phải tên tệp OCO-2 Lite (oco2_LtCO2_YYMMDD_...): {file_name!r}")
    yy, mm, dd = (int(g) for g in m.groups())
    try:
        return date(2000 + yy, mm, dd)
    except ValueError:
        raise ValueError(f"ngày không hợp lệ trong tên tệp: {file_name!r}") from None


def oco2_version_from_name(file_name: str) -> str:
    """Suy phiên bản sản phẩm từ mã build trong tên tệp OCO-2 Lite (vd ``B11210Ar`` → ``11.2r``)."""
    m = _OCO2_BUILD.match(file_name)
    if not m:
        raise ValueError(f"không suy được version từ tên tệp OCO-2: {file_name!r}")
    major, minor = m.groups()
    return f"{int(major)}.{int(minor)}r"


def gosat2_day_from_name(file_name: str) -> date:
    """Ngày UTC ghi trong tên tệp GOSAT-2 (``GOSAT2TFTS2YYYYMMDD_02SWFPV...h5``)."""
    m = _GOSAT2_NAME.match(file_name)
    if not m:
        raise ValueError(
            f"không phải tên tệp GOSAT-2 (GOSAT2TFTS2YYYYMMDD_02SWFPV...h5): {file_name!r}"
        )
    yyyy, mm, dd, _ = (int(g) for g in m.groups())
    try:
        return date(yyyy, mm, dd)
    except ValueError:
        raise ValueError(f"ngày không hợp lệ trong tên tệp GOSAT-2: {file_name!r}") from None


def gosat2_version_from_name(file_name: str) -> str:
    """Phiên bản sản phẩm trong tên tệp GOSAT-2 (vd ``V0220`` → ``0220``)."""
    m = _GOSAT2_NAME.match(file_name)
    if not m:
        raise ValueError(f"không suy được version từ tên tệp GOSAT-2: {file_name!r}")
    return m.group(4)


def detect_sounding_source(file_name: str) -> str:
    """Nhận diện nguồn vệ tinh (``oco2`` hoặc ``gosat2``) từ tên tệp."""
    if _OCO2_NAME.match(file_name):
        return OCO2_SOURCE
    if _GOSAT2_NAME.match(file_name):
        return GOSAT2_SOURCE
    lower = file_name.lower()
    if lower.endswith(".nc4"):
        return OCO2_SOURCE
    if lower.endswith(".h5"):
        return GOSAT2_SOURCE
    raise ValueError(f"không nhận diện được nguồn dữ liệu từ tên tệp: {file_name!r}")


def sounding_day_from_name(source: str, file_name: str) -> date:
    """Ngày UTC từ tên tệp theo ``source``."""
    if source == OCO2_SOURCE:
        return oco2_day_from_name(file_name)
    if source == GOSAT2_SOURCE:
        return gosat2_day_from_name(file_name)
    raise ValueError(f"nguồn không hỗ trợ: {source!r}")


def sounding_version_from_name(source: str, file_name: str) -> str:
    """Phiên bản từ tên tệp theo ``source``."""
    if source == OCO2_SOURCE:
        return oco2_version_from_name(file_name)
    if source == GOSAT2_SOURCE:
        return gosat2_version_from_name(file_name)
    raise ValueError(f"nguồn không hỗ trợ: {source!r}")


def default_product_for(source: str) -> str:
    """Tên sản phẩm mặc định trong ``raw_files`` theo ``source``."""
    if source == OCO2_SOURCE:
        return OCO2_SHORT_NAME
    if source == GOSAT2_SOURCE:
        return GOSAT2_PRODUCT
    raise ValueError(f"nguồn không hỗ trợ: {source!r}")


def grid_shape(
    aoi: tuple[float, float, float, float] = AOI, res_deg: float = GRID_RES_DEG
) -> tuple[int, int]:
    """Kích thước lưới ``(n_lat, n_lon)``. AOI phải chia hết cho độ phân giải."""
    if res_deg <= 0:
        raise ValueError(f"độ phân giải phải > 0, nhận được {res_deg!r}")
    west, south, east, north = aoi
    if not (west < east and south < north):
        raise ValueError(f"AOI không hợp lệ (west<east, south<north): {aoi!r}")
    n_lat, n_lon = (north - south) / res_deg, (east - west) / res_deg
    if abs(n_lat - round(n_lat)) > 1e-6 or abs(n_lon - round(n_lon)) > 1e-6:
        raise ValueError(f"AOI {aoi!r} không chia hết cho độ phân giải {res_deg!r}")
    return round(n_lat), round(n_lon)
