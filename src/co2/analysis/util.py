"""Hàm thuần dùng chung cho các tác vụ xử lý (chỉ numpy/pandas, không kéo thư viện học máy)."""

import numpy as np
import pandas as pd

EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1, lon1, lat2, lon2):
    """Khoảng cách đại cầu (km); nhận số hoặc mảng (broadcast)."""
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = (
        np.sin(np.radians(lat2 - lat1) / 2) ** 2
        + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))


def period_label(ts: pd.Series, period: str) -> pd.Series:
    """Nhãn kỳ của từng thời điểm: `month` → 2025-03, `year` → 2025, `all` → Toàn bộ, mặc định quý → Q1-2025."""
    if period == "month":
        return ts.dt.strftime("%Y-%m")
    if period == "year":
        return ts.dt.year.astype(str)
    if period == "all":
        return pd.Series("Toàn bộ", index=ts.index)
    return "Q" + ((ts.dt.month - 1) // 3 + 1).astype(str) + "-" + ts.dt.year.astype(str)
