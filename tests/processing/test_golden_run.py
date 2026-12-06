"""Golden test toàn pipeline: xử lý tệp RAW **thật** (trên S3) và so với đầu ra cũ của prototype M4.

- Danh mục: sao chép dòng `raw_files` của một số ngày mẫu từ CSDL `co2` thật sang CSDL tạm; object
  RAW trên S3 chỉ được **đọc**.
- Đầu ra ghi vào tiền tố tạm (`layout`) và `processing_runs` của CSDL tạm: không đụng dữ liệu thật.
- So **đúng từng giá trị** (không dung sai): `n_obs`, `xco2_mean`, `xco2_std`, `xco2_unc_mean` của
  Zarr, và từng sounding của Parquet.

Tự bỏ qua nếu thiếu dữ liệu cũ của prototype hoặc danh mục thật chưa có các ngày mẫu.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest

from co2 import domain
from co2.processing import Params
from co2.processing.pipeline import run
from co2.storage import list_raw_files, register_raw_file, zarr_io
from co2.storage.parquet_io import read_geoparquet

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "m4-xu-ly-song-song" / "data" / "processed"
OLD_ZARR = OLD / "grid" / "xco2_daily_0p1deg.zarr"
OLD_LOG = OLD / "processing_log.json"

if not (OLD_ZARR.exists() and OLD_LOG.exists()):
    pytest.skip("không còn dữ liệu prototype cũ", allow_module_level=True)

# 2026-01-20 có một sounding sát biên ô (float32(18.4)); các ngày còn lại trải trên tháng 1, 7, 9
SAMPLE = [
    date(2026, 1, 20),
    date(2026, 1, 7),
    date(2026, 1, 31),
    date(2026, 7, 6),
    date(2026, 9, 2),
]


def _old_ok_days() -> set[date]:
    log = json.loads(OLD_LOG.read_text("utf-8"))
    return {
        date.fromisoformat(v["day"])
        for k, v in log.items()
        if k.startswith("oco2") and v["status"] == "OK"
    }


@pytest.fixture
def seeded(migrated):
    """Sao chép dòng danh mục của các ngày mẫu từ CSDL thật sang CSDL tạm."""
    try:
        real = list_raw_files(
            source=domain.OCO2_SOURCE, version=domain.OCO2_VERSION, status="REGISTERED"
        )
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"không đọc được danh mục thật: {e}")
    by_day = {domain.oco2_day_from_name(r.file_name): r for r in real}
    days = [d for d in SAMPLE if d in by_day and d in _old_ok_days()]
    if len(days) < 3:
        pytest.skip("danh mục thật thiếu các ngày mẫu")
    for d in days:
        r = by_day[d]
        register_raw_file(
            source=r.source, product=r.product, version=r.version, file_name=r.file_name,
            object_key=r.object_key, time_start=r.time_start, time_end=r.time_end,
            size_bytes=r.size_bytes, checksum=r.checksum, engine=migrated,
        )  # fmt: skip
    return sorted(days)


def _old_grid(day: date):
    import xarray as xr

    ds = xr.open_zarr(OLD_ZARR, consolidated=False)
    try:
        return ds.sel(time=pd.Timestamp(day)).load()
    finally:
        ds.close()


def _old_soundings(day: date) -> gpd.GeoDataFrame:
    p = (
        OLD / "soundings" / "source=oco2" / f"year={day:%Y}" / f"month={day:%m}"
        / f"part-{day:%Y%m%d}.parquet"
    )  # fmt: skip
    return gpd.read_parquet(p) if p.exists() else gpd.GeoDataFrame()


def test_pipeline_matches_prototype_exactly_and_is_idempotent(seeded, migrated, layout, tmp_path):
    p = Params()
    kw = {"engine": migrated, "layout": layout, "tmp_root": tmp_path}
    s = run(seeded[0], seeded[-1], p, **kw)
    assert (s.n_files, s.ok, s.n_errors) == (len(seeded), len(seeded), 0)
    assert s.download_s > 0 and s.compute_s > 0

    ds = zarr_io.open_grid(layout.grid_zarr(p.res_deg))
    new_snd = read_geoparquet(layout.soundings("oco2", 2026, 1))
    try:
        for d in seeded:
            old, new = _old_grid(d), ds.sel(time=pd.Timestamp(d)).load()
            for name in ("n_obs", "xco2_mean", "xco2_std", "xco2_unc_mean"):
                np.testing.assert_array_equal(
                    new[name].values, old[name].values, err_msg=f"{d} {name}"
                )
            assert int(new["n_obs"].sum()) > 0, d
    finally:
        ds.close()

    for d in seeded:
        old = _old_soundings(d).sort_values("time").reset_index(drop=True)
        month = (
            new_snd if d.month == 1 else read_geoparquet(layout.soundings("oco2", d.year, d.month))
        )
        new = month[month["file_day"] == d.isoformat()].sort_values("time").reset_index(drop=True)
        assert len(new) == len(old) > 0, d
        np.testing.assert_array_equal(new["xco2"].values, old["xco2"].values)
        np.testing.assert_array_equal(
            new["xco2_uncertainty"].values, old["xco2_uncertainty"].values
        )
        np.testing.assert_array_equal(
            new["xco2_quality_flag"].values, old["xco2_quality_flag"].values
        )
        np.testing.assert_array_equal(new["sounding_id"].values, old["sounding_id"].values)
        assert new["time"].tolist() == old["time"].tolist()
        np.testing.assert_array_equal(new.geometry.x.values, old.geometry.x.values)
        np.testing.assert_array_equal(new.geometry.y.values, old.geometry.y.values)

    # Idempotent ở tầng ứng dụng: chạy lại cùng tham số → bỏ qua hết, không đổi dữ liệu
    before = read_geoparquet(layout.soundings("oco2", 2026, 1))
    s2 = run(seeded[0], seeded[-1], p, **kw)
    assert (s2.skipped, s2.ok) == (len(seeded), 0)
    after = read_geoparquet(layout.soundings("oco2", 2026, 1))
    assert len(after) == len(before)

    # --force: làm lại, kết quả y hệt, không nhân đôi sounding
    s3 = run(seeded[0], seeded[-1], p, force=True, **kw)
    assert s3.ok == len(seeded)
    again = read_geoparquet(layout.soundings("oco2", 2026, 1))
    assert len(again) == len(before)
    assert again["xco2"].tolist() == before["xco2"].tolist()
