"""M4.4 Spatial Subsetter: mặt nạ AOI. Hàm thuần."""

from __future__ import annotations

import numpy as np


def aoi_mask(
    lat: np.ndarray, lon: np.ndarray, aoi: tuple[float, float, float, float]
) -> np.ndarray:
    """Điểm trong AOI, **gồm cả biên** (khớp cách đếm ``n_aoi`` của validator M1).
    Tọa độ NaN → False."""
    w, s, e, n = aoi
    with np.errstate(invalid="ignore"):
        return (lon >= w) & (lon <= e) & (lat >= s) & (lat <= n)
