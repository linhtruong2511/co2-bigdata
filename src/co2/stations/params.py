"""Tham số chuẩn hóa dữ liệu trạm. Băm (``hash``) quyết định có xử lý lại tệp RAW đã xử lý không.

CSV thô **không ghi đơn vị và múi giờ**; các giả định dưới đây dựa trên mức giá trị điển hình và
chu kỳ bức xạ của dữ liệu, **chưa được nhà cung cấp xác nhận**. Đổi bất kỳ giá trị nào (kể cả
các bảng hằng) → băm đổi → ``process`` coi là chưa xử lý với tham số mới. Đổi *code* mà tham số
giữ nguyên thì tăng ``rules_version`` hoặc dùng ``force``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

STAGE = "station"

# Cột CSV thô -> tên chỉ tiêu chuẩn (port từ legacy/m1-thu-nhận/config.py::STATION_PARAMS).
# Cột không có ở đây (ví dụ "Wind Spd (sai)") bị bỏ và được báo trong NormalizeStats.
PARAMETER_COLUMNS: dict[str, str] = {
    "CO": "co",
    "NO": "no",
    "NO2": "no2",
    "NOx": "nox",
    "O3": "o3",
    "SO2": "so2",
    "PM-1": "pm1",
    "PM-2-5": "pm2_5",
    "PM-10": "pm10",
    "TSP": "tsp",
    "Tốc độ gió": "wind_speed",
    "Hướng gió": "wind_dir",
    "Compass": "compass",
    "Nhiệt độ": "temperature",
    "Độ ẩm": "humidity",
    "RH": "humidity",
    "Áp suất khí quyển": "pressure",
    "Lượng mưa": "rainfall",
    "Rain density": "rain_density",
    "Radiation": "radiation",
}

# Chỉ tiêu -> (đơn vị chuẩn, (ok_min, ok_max), (abs_min, abs_max)).
# Ngoài khoảng "abs" -> qc_flag 2 (loại); trong abs nhưng ngoài "ok" -> qc_flag 1 (nghi ngờ).
# CO chuẩn hóa về µg/m³ (khớp mô hình CO→CO2 của co2_app); legacy M1 dùng mg/m³.
QC_RANGES: dict[str, tuple[str, tuple[float, float], tuple[float, float]]] = {
    "co": ("ug/m3", (0, 15000), (0, 30000)),
    "no": ("ug/m3", (0, 1000), (0, 10000)),
    "no2": ("ug/m3", (0, 500), (0, 10000)),
    "nox": ("ug/m3", (0, 1500), (0, 10000)),
    "o3": ("ug/m3", (0, 500), (0, 10000)),
    "so2": ("ug/m3", (0, 500), (0, 10000)),
    "pm1": ("ug/m3", (0, 500), (0, 10000)),
    "pm2_5": ("ug/m3", (0, 500), (0, 10000)),
    "pm10": ("ug/m3", (0, 1000), (0, 10000)),
    "tsp": ("ug/m3", (0, 2000), (0, 20000)),
    "wind_speed": ("m/s", (0, 40), (0, 80)),
    "wind_dir": ("deg", (0, 360), (0, 360)),
    "compass": ("deg", (0, 360), (0, 360)),
    "temperature": ("degC", (-5, 45), (-20, 60)),
    "humidity": ("%", (1, 100), (0, 100)),
    "pressure": ("hPa", (850, 1090), (300, 1100)),
    "rainfall": ("mm", (0, 100), (0, 500)),
    "rain_density": ("unknown", (0, 1000), (0, 1000)),
    "radiation": ("W/m2", (0, 1400), (0, 2000)),
}

# Khi áp suất bị loại (qc_flag 2) thì cả nhóm khí tượng cùng giờ bị coi là nghi ngờ (thiết bị
# tắt/khởi động lại làm các cảm biến cùng về ~0).
MET_GROUP: tuple[str, ...] = (
    "temperature",
    "humidity",
    "wind_speed",
    "wind_dir",
    "compass",
    "rainfall",
    "rain_density",
    "radiation",
)

# So sánh chữ thường.
MISSING_TOKENS: frozenset[str] = frozenset({"", "nan", "null", "none", "na", "n/a"})


@dataclass(frozen=True)
class StationParams:
    # Múi giờ của cột getTime (suy ra từ chu kỳ bức xạ: đỉnh 12–13h). Không có DST.
    tz: str = "Asia/Ho_Chi_Minh"
    # CO trộn đơn vị trong cùng tệp (01/2025 ≈ 850–3500 µg/m³, từ 03/2025 ≈ 1–2 mg/m³).
    # Ngày địa phương có trung vị CO trong (0, ngưỡng) thì coi là mg/m³ và nhân hệ số
    # (port từ co2_app.processing.conversion.qc_station_co).
    co_unit_threshold: float = 20.0
    co_unit_factor: float = 1000.0
    # CO sau quy đổi dưới mức này (µg/m³) coi là nghi ngờ (qc_flag 1): ngày có trung vị ngay trên
    # ngưỡng đơn vị (vd 21,3) không được quy đổi nhưng cũng không thể là nồng độ thật.
    co_suspect_below: float = 200.0
    # Tăng khi đổi logic code mà các tham số trên không đổi.
    rules_version: str = "2"

    def to_dict(self) -> dict:
        return {
            "tz": self.tz,
            "co_unit_threshold": self.co_unit_threshold,
            "co_unit_factor": self.co_unit_factor,
            "co_suspect_below": self.co_suspect_below,
            "rules_version": self.rules_version,
            "parameter_columns": PARAMETER_COLUMNS,
            "qc_ranges": {k: [v[0], list(v[1]), list(v[2])] for k, v in QC_RANGES.items()},
            "met_group": list(MET_GROUP),
            "missing_tokens": sorted(MISSING_TOKENS),
        }

    def hash(self) -> str:
        """12 ký tự hex, ổn định giữa các lần chạy (cùng công thức với ``processing.params``)."""
        payload = json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=True)
        return hashlib.sha1(payload.encode()).hexdigest()[:12]


DEFAULT_PARAMS = StationParams()

# Danh mục trạm có băm RIÊNG (không phụ thuộc StationParams): đổi quy tắc số đo hoặc `--force`
# không được nạp lại danh mục, vì sẽ ghi đè chỉnh sửa tay trên UI. Tăng khi đổi `parse_catalog`.
CATALOG_RULES_VERSION = "1"


def catalog_hash() -> str:
    payload = json.dumps({"catalog_rules_version": CATALOG_RULES_VERSION}, sort_keys=True)
    return hashlib.sha1(payload.encode()).hexdigest()[:12]
