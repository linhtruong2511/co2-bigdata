"""M4.3 QC Filter: giữ sounding chất lượng tốt, loại giá trị ngoài khoảng vật lý. Hàm thuần."""

from __future__ import annotations

import numpy as np
import pandas as pd

from co2.processing.params import Params


def qc_mask(df: pd.DataFrame, p: Params) -> np.ndarray:
    """Mặt nạ bool: XCO2 và độ bất định hữu hạn, độ bất định > 0, XCO2 trong khoảng vật lý,
    (nếu ``require_flag0``) ``xco2_quality_flag == 0``, và (nếu có cột ``time``) ``time`` hợp lệ
    (không NaT). Thiếu cột bắt buộc → ``KeyError``."""
    xco2 = df["xco2"].to_numpy()
    unc = df["xco2_uncertainty"].to_numpy()
    with np.errstate(invalid="ignore"):  # so sánh với NaN cho False, không cần cảnh báo
        ok = np.isfinite(xco2) & np.isfinite(unc) & (unc > 0)
        ok &= (xco2 >= p.xco2_min) & (xco2 <= p.xco2_max)
        if p.require_flag0:
            ok &= df["xco2_quality_flag"].to_numpy() == 0
    if "time" in df.columns:  # thời gian không hợp lệ (NaT, vd "-" ở GOSAT-2) bị loại
        ok &= df["time"].notna().to_numpy()
    return ok


def apply_qc(df: pd.DataFrame, p: Params) -> pd.DataFrame:
    return df[qc_mask(df, p)].reset_index(drop=True)
