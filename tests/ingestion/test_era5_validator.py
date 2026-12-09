"""Validator ERA5 (M1.3) trên tệp NetCDF giả: không cần mạng, Postgres hay S3."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime

import numpy as np
import pytest
from tests.helpers_era5 import make_era5_ds, write_day_file

from co2 import domain
from co2.ingestion.validator import validate_era5, validator_for
from co2.storage.raw_io import file_sha256

DAY = date(2026, 1, 15)
NAME = "era5_sl_20260115.nc"


def test_valid_file(tmp_path):
    p = write_day_file(tmp_path / NAME, DAY)
    v = validate_era5(p, day=DAY)
    assert v.ok and v.reject_reason is None and v.checksum == file_sha256(p)
    assert v.size_bytes == p.stat().st_size
    info = v.info
    assert (info.n_total, info.n_aoi) == (24, 81 * 73)  # 24 giờ; lưới ERA5 0,25° phủ AOI
    assert info.time_start == datetime(2026, 1, 15, 0, tzinfo=UTC)
    assert info.time_end == datetime(2026, 1, 15, 23, tzinfo=UTC)
    assert info.footprint.bounds == domain.AOI


def test_registered_through_the_source_table(tmp_path):
    assert validator_for("era5") is validate_era5
    p = write_day_file(tmp_path / NAME, DAY)
    assert validator_for("era5")(p, day=DAY).ok


def test_day_is_inferred_when_not_given(tmp_path):
    p = write_day_file(tmp_path / NAME, DAY)
    assert validate_era5(p).info.time_start.date() == DAY


def test_time_dimension_named_time_is_accepted(tmp_path):
    p = write_day_file(tmp_path / NAME, DAY, tname="time")
    assert validate_era5(p, day=DAY).ok


def test_expver_dimension_is_collapsed(tmp_path):
    p = tmp_path / NAME
    make_era5_ds([DAY], expver=True).to_netcdf(p, engine="h5netcdf")
    assert validate_era5(p, day=DAY).ok


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"vars_": ["u10", "v10", "t2m"]}, "thiếu biến"),
        ({"hours": range(23)}, "không đủ 24 mốc giờ"),
        ({"hours": [0, *range(23)]}, "không liên tục"),  # hai mốc 00:00, thiếu 23:00
        ({"nan_var": "blh"}, "toàn NaN"),
        ({"lat": np.arange(20, 4.99, -0.25)}, "không phủ AOI theo vĩ độ"),
        ({"lon": np.arange(100, 110.01, 0.25)}, "không phủ AOI theo kinh độ"),
    ],
)
def test_rejected_for_bad_content(tmp_path, kw, reason):
    p = write_day_file(tmp_path / NAME, DAY, **kw)
    v = validate_era5(p, day=DAY)
    assert not v.ok and reason in v.reject_reason and v.info is None
    assert v.checksum == file_sha256(p)  # vẫn có checksum để ghi REJECTED


def test_rejects_wrong_day_in_content(tmp_path):
    p = write_day_file(tmp_path / NAME, date(2026, 1, 16))
    v = validate_era5(p, day=DAY)
    assert not v.ok and "ngày 2026-01-16" in v.reject_reason


def test_rejects_two_days_in_one_file(tmp_path):
    p = tmp_path / NAME
    make_era5_ds([DAY, date(2026, 1, 16)]).to_netcdf(p, engine="h5netcdf")
    v = validate_era5(p, day=DAY)
    assert not v.ok and "không đủ 24 mốc giờ" in v.reject_reason


def test_not_a_netcdf_file_is_rejected_not_raised(tmp_path):
    p = tmp_path / NAME
    p.write_bytes(b"khong phai netcdf")
    v = validate_era5(p, day=DAY)
    assert not v.ok and "không mở được tệp" in v.reject_reason
    empty = tmp_path / "empty.nc"
    empty.write_bytes(b"")
    assert validate_era5(empty).reject_reason == "tệp rỗng"


def test_published_checksum_mismatch(tmp_path):
    p = write_day_file(tmp_path / NAME, DAY)
    v = validate_era5(p, day=DAY, expected_checksum="0" * 64)
    assert not v.ok and "checksum không khớp" in v.reject_reason


def test_out_of_range_values_only_warn(tmp_path, caplog):
    p = write_day_file(
        tmp_path / NAME,
        DAY,
        field=lambda v, h, la, lo: np.full(la.shape, 500.0 if v == "t2m" else 1.0),
    )
    with caplog.at_level(logging.WARNING, logger="co2.ingestion.validator"):
        v = validate_era5(p, day=DAY)
    assert v.ok  # t2m = 500 K ngoài khoảng 230..330 nhưng chỉ cảnh báo
    assert any("t2m" in r.message and "ngoài khoảng" in r.message for r in caplog.records)
