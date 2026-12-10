"""Golden test phần tính thuần: kết quả phải khớp **đúng** đầu ra cũ của prototype M4.

Đọc tệp Lite cũ trên đĩa (``legacy/m1-thu-nhận/data/raw``) bằng h5py trong chính test (package không
làm I/O ở phần này), chạy ``aoi_mask → apply_qc → grid_day`` rồi so với Zarr cũ
(``legacy/m4-xu-ly-song-song/data/processed``). Tự bỏ qua nếu dữ liệu cũ không còn.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from co2.processing import Params, aoi_mask, apply_qc, grid_day

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "legacy" / "m1-thu-nhận" / "data" / "raw" / "oco2" / "11.3r"
OLD = ROOT / "legacy" / "m4-xu-ly-song-song" / "data" / "processed"
ZARR = OLD / "grid" / "xco2_daily_0p1deg.zarr"
LOG = OLD / "processing_log.json"

pytestmark = [
    pytest.mark.golden,
    pytest.mark.skipif(
        not (RAW.exists() and ZARR.exists() and LOG.exists()),
        reason="không còn dữ liệu prototype cũ",
    ),
]

_NAME = re.compile(r"oco2_LtCO2_(\d\d)(\d\d)(\d\d)_")
# 2026-01-20 có một sounding float32(18.4)=18.39999962 sát biên ô: chỉ khớp khi tính chỉ số ô
# bằng độ chính xác float32 của tệp (xem docstring grid_day)
SAMPLE_DAYS = ["2026-01-20", "2026-01-07", "2026-01-31", "2026-07-06", "2026-07-24", "2026-09-02"]


def _old_log_days() -> set[str]:
    log = json.loads(LOG.read_text("utf-8"))
    return {v["day"] for v in log.values() if v.get("status") == "OK"}


def _read(path: Path, p: Params) -> pd.DataFrame:
    import h5py

    with h5py.File(path, "r") as f:
        lat, lon = f["latitude"][:], f["longitude"][:]
        idx = np.flatnonzero(aoi_mask(lat, lon, p.aoi))
        return pd.DataFrame(
            {
                "lat": lat[idx],
                "lon": lon[idx],
                "xco2": f["xco2"][:][idx],
                "xco2_uncertainty": f["xco2_uncertainty"][:][idx],
                "xco2_quality_flag": f["xco2_quality_flag"][:][idx],
            }
        )


def _files_by_day() -> dict[str, Path]:
    out = {}
    for path in RAW.rglob("*.nc4"):
        m = _NAME.match(path.name)
        out[date(2000 + int(m[1]), int(m[2]), int(m[3])).isoformat()] = path
    return out


def test_params_hash_equals_hash_in_old_processing_log():
    log = json.loads(LOG.read_text("utf-8"))
    assert Params().hash() in {v.get("params_hash") for v in log.values()}


def test_grid_day_matches_prototype_output_exactly():
    import xarray as xr

    p = Params()
    files, ok_days = _files_by_day(), _old_log_days()
    days = [d for d in SAMPLE_DAYS if d in files and d in ok_days]
    assert len(days) >= 3, "không đủ ngày mẫu trong dữ liệu cũ"
    ds = xr.open_zarr(ZARR, consolidated=False)
    try:
        total = 0
        for d in days:
            g = grid_day(apply_qc(_read(files[d], p), p), p)
            old = ds.sel(time=pd.Timestamp(d)).load()
            total += int(g["n_obs"].sum())
            np.testing.assert_array_equal(g["n_obs"], old["n_obs"].values, err_msg=d)
            for name in ("xco2_mean", "xco2_std", "xco2_unc_mean"):
                np.testing.assert_array_equal(g[name], old[name].values, err_msg=f"{d} {name}")
        assert total > 0  # không phải so hai lưới rỗng
    finally:
        ds.close()
