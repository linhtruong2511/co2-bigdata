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
