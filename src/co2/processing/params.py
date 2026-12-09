"""Tham số xử lý M4. Băm (``hash``) của chúng quyết định có xử lý lại tệp RAW đã xử lý hay không.

Đổi bất kỳ trường nào (AOI, độ phân giải, ngưỡng QC) → băm đổi → ``processing_runs`` coi là chưa xử
lý với tham số mới. Đổi *code* mà tham số giữ nguyên thì băm không đổi: dùng ``force=True``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

from co2 import domain


@dataclass(frozen=True)
class Params:
    aoi: tuple[float, float, float, float] = domain.AOI  # west, south, east, north
    res_deg: float = domain.GRID_RES_DEG
    xco2_min: float = 300.0
    xco2_max: float = 550.0
    require_flag0: bool = True

    def __post_init__(self):
        object.__setattr__(self, "aoi", tuple(float(x) for x in self.aoi))
        if not self.xco2_min < self.xco2_max:
            raise ValueError(f"xco2_min < xco2_max, nhận {self.xco2_min!r}, {self.xco2_max!r}")
        self.shape  # noqa: B018 - kiểm tra AOI/độ phân giải hợp lệ ngay khi tạo

    @property
    def shape(self) -> tuple[int, int]:
        """``(n_lat, n_lon)``."""
        return domain.grid_shape(self.aoi, self.res_deg)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["aoi"] = list(self.aoi)
        return d

    def hash(self) -> str:
        """12 ký tự hex, ổn định giữa các lần chạy (cùng công thức với prototype M4)."""
        return hashlib.sha1(json.dumps(self.to_dict(), sort_keys=True).encode()).hexdigest()[:12]


#: Giờ UTC lấy làm "lúc vệ tinh bay qua" khi trích biến phụ trợ: OCO-2 qua Việt Nam ~13:30 địa
#: phương (UTC+7) ≈ 06:30 UTC.
OVERPASS_HOUR_UTC = 6
#: Đổi khi đổi cách tính biến phụ trợ (nằm trong băm nên các ngày ERA5 sẽ được xử lý lại).
AUX_VERSION = "1"


@dataclass(frozen=True)
class AuxParams:
    """Tham số M4.6 (ERA5 → lưới phụ trợ). Băm riêng, **không** phụ thuộc ngưỡng QC của XCO2.

    Cùng AOI/độ phân giải với ``Params`` (lưới phụ trợ phải trùng lưới XCO2 để ghép ô-theo-ô).
    """

    aoi: tuple[float, float, float, float] = domain.AOI
    res_deg: float = domain.GRID_RES_DEG
    overpass_hour_utc: int = OVERPASS_HOUR_UTC
    version: str = AUX_VERSION

    def __post_init__(self):
        object.__setattr__(self, "aoi", tuple(float(x) for x in self.aoi))
        if not 0 <= self.overpass_hour_utc <= 23:
            raise ValueError(f"overpass_hour_utc phải trong 0..23, nhận {self.overpass_hour_utc!r}")
        self.shape  # noqa: B018 - kiểm tra AOI/độ phân giải hợp lệ ngay khi tạo

    @property
    def shape(self) -> tuple[int, int]:
        return domain.grid_shape(self.aoi, self.res_deg)

    def grid(self) -> Params:
        """``Params`` cùng lưới (để dùng ``gridding.coords``)."""
        return Params(aoi=self.aoi, res_deg=self.res_deg)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["aoi"] = list(self.aoi)
        return d

    def hash(self) -> str:
        """12 ký tự hex, ổn định giữa các lần chạy."""
        return hashlib.sha1(json.dumps(self.to_dict(), sort_keys=True).encode()).hexdigest()[:12]
