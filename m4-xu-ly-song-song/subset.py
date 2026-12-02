"""M4.4 Spatial Subsetter: mặt nạ AOI (bao gồm cả biên, khớp cách đếm của M1)."""
from __future__ import annotations

import numpy as np


def aoi_mask(lat: np.ndarray, lon: np.ndarray, aoi: tuple) -> np.ndarray:
    w, s, e, n = aoi
    return (lon >= w) & (lon <= e) & (lat >= s) & (lat <= n)
