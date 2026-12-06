"""Cấu hình M4: AOI, lưới, ngưỡng QC, đường dẫn (đọc dữ liệu RAW của M1)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"                      # gốc đầu ra mặc định: data/processed/...

M1_DIR = ROOT.parent / "m1-thu-nhận"
M1_RAW_DIR = M1_DIR / "data" / "raw"
M1_MANIFEST = M1_DIR / "data" / "manifest.json"
M1_OBS_DIR = M1_DIR / "data" / "obs"          # dữ liệu trạm đã chuẩn hóa (M1.4): stations.parquet, measurements/

# M4.6: ERA5 từ M1 (một tệp/ngày UTC: u10, v10, t2m, blh, sp, tp; 24 giờ; lưới 0,25°)
ERA5_SOURCE = "era5"
ERA5_VERSION = "single-levels"
OVERPASS_HOUR_UTC = 6      # OCO-2 qua Việt Nam ~13:30 giờ địa phương (UTC+7) ~ 06:30 UTC
AUX_VERSION = "1"          # đổi khi đổi cách tính biến phụ trợ

# M4.7: chỉ tiêu trạm đưa vào bảng ghép (khí đốt nhiên liệu và bụi; khí tượng đã có từ ERA5)
STATION_FEATURE_PARAMS = ("co", "no", "no2", "nox", "o3", "so2", "pm1", "pm2_5", "pm10", "tsp")

# Trục thời gian cố định của Zarr (chunk chỉ tồn tại ở ngày đã ghi nên không tốn dung lượng)
TIME_START = date(2014, 9, 1)
TIME_END = date(2030, 12, 31)


def load_m1_config():
    """Nạp config.py của M1 theo đường dẫn (tránh va tên module `config`)."""
    spec = importlib.util.spec_from_file_location("m1_config", M1_DIR / "config.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@dataclass(frozen=True)
class Params:
    """Tham số xử lý; băm của chúng quyết định có xử lý lại tệp đã xử lý hay không."""
    aoi: tuple = (100.0, 5.0, 118.0, 25.0)    # west, south, east, north
    res_deg: float = 0.1
    xco2_min: float = 300.0
    xco2_max: float = 550.0
    require_flag0: bool = True

    @property
    def res_label(self) -> str:
        return f"{self.res_deg:g}".replace(".", "p")

    @property
    def shape(self) -> tuple[int, int]:
        """(n_lat, n_lon)"""
        w, s, e, n = self.aoi
        nlat, nlon = (n - s) / self.res_deg, (e - w) / self.res_deg
        if abs(nlat - round(nlat)) > 1e-6 or abs(nlon - round(nlon)) > 1e-6:
            raise ValueError("AOI phải chia hết cho độ phân giải lưới")
        return int(round(nlat)), int(round(nlon))

    def to_dict(self) -> dict:
        d = asdict(self)
        d["aoi"] = list(self.aoi)
        return d

    def hash(self) -> str:
        return hashlib.sha1(json.dumps(self.to_dict(), sort_keys=True).encode()).hexdigest()[:12]


@dataclass(frozen=True)
class AuxParams:
    """Tham số riêng của M4.6 (cùng lưới với Params)."""
    overpass_hour_utc: int = OVERPASS_HOUR_UTC
    version: str = AUX_VERSION

    def hash(self, p: Params) -> str:
        payload = json.dumps([p.hash(), self.overpass_hour_utc, self.version])
        return hashlib.sha1(payload.encode()).hexdigest()[:12]


@dataclass(frozen=True)
class CollocParams:
    """Tham số M4.7. Mặc định 100 km vì quỹ đạo OCO-2 hẹp: với 50 km, tháng 1/2026 không có
    sounding nào gần 5 trạm Quảng Ninh; với 100 km có ~300."""
    radius_km: float = 100.0
    window_hours: int = 3          # cửa sổ ±T giờ quanh giờ tròn gần nhất của sounding

    def hash(self) -> str:
        return hashlib.sha1(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()[:12]
