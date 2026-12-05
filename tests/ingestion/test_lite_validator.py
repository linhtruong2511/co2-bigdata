"""Test validator OCO-2 Lite (M1.3) trên tệp HDF5 giả lập nhỏ; không cần Postgres/S3."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from co2.domain import LITE_VARS
from co2.ingestion import validate_lite
from co2.storage.raw_io import file_sha256

DAY = date(2026, 1, 1)


def test_valid_file(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / "ok.nc4", day=DAY)
    v = validate_lite(p, day=DAY)
    assert v.ok and v.reject_reason is None
    assert v.checksum == file_sha256(p) and v.size_bytes == p.stat().st_size
    assert v.info.n_total == 6 and v.info.n_aoi == 4
    assert v.info.time_start == datetime(2026, 1, 1, 1, 0, tzinfo=UTC)
    assert v.info.time_end == datetime(2026, 1, 1, 1, 5, tzinfo=UTC)


def test_footprint_is_bbox_of_soundings_inside_aoi(tmp_path, make_lite_file):
    # 4 điểm trong AOI: lon 102..110, lat 10..24; 2 điểm ngoài (lon 120/0) không được tính
    v = validate_lite(make_lite_file(tmp_path / "a.nc4"))
    assert v.info.footprint.bounds == (102.0, 10.0, 110.0, 24.0)
    assert v.info.footprint.is_valid


def test_no_sounding_in_aoi_is_valid_without_footprint(tmp_path, make_lite_file):
    """Quỹ đạo không qua Việt Nam: tệp vẫn hợp lệ (khoảng 1/6 số ngày thực tế)."""
    p = make_lite_file(tmp_path / "far.nc4", lat=(50.0, 51.0), lon=(0.0, 1.0))
    v = validate_lite(p)
    assert v.ok and v.info.n_aoi == 0 and v.info.footprint is None


def test_single_point_in_aoi_gives_non_degenerate_polygon(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / "one.nc4", lat=(10.0, 50.0), lon=(105.0, 0.0))
    fp = validate_lite(p).info.footprint
    assert fp.is_valid and fp.area > 0
    assert fp.contains(fp.centroid) and fp.bounds[0] < 105.0 < fp.bounds[2]


def test_aoi_boundary_is_inclusive(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / "edge.nc4", lat=(5.0, 25.0), lon=(100.0, 118.0))
    assert validate_lite(p).info.n_aoi == 2


@pytest.mark.parametrize("missing", list(LITE_VARS.values()))
def test_missing_required_variable_is_rejected(tmp_path, make_lite_file, missing):
    v = validate_lite(make_lite_file(tmp_path / "m.nc4", drop=missing))
    assert not v.ok and v.info is None
    assert "thiếu biến" in v.reject_reason and missing in v.reject_reason
    assert v.checksum is not None  # vẫn có checksum để đăng ký REJECTED


def test_not_an_hdf5_file_is_rejected_not_raised(tmp_path):
    p = tmp_path / "bad.nc4"
    p.write_bytes(b"this is not hdf5" * 100)
    v = validate_lite(p)
    assert not v.ok and "không mở được tệp" in v.reject_reason


def test_truncated_file_is_rejected(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / "t.nc4")
    data = p.read_bytes()
    p.write_bytes(data[: len(data) // 2])
    v = validate_lite(p)
    assert not v.ok and v.reject_reason  # mở lỗi hoặc đọc lỗi, đều là REJECTED


def test_empty_file_is_rejected(tmp_path):
    p = tmp_path / "empty.nc4"
    p.write_bytes(b"")
    v = validate_lite(p)
    assert not v.ok and v.reject_reason == "tệp rỗng" and v.checksum is None


def test_missing_local_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        validate_lite(tmp_path / "khong_co.nc4")


def test_expected_checksum(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / "c.nc4")
    good = file_sha256(p)
    assert validate_lite(p, expected_checksum=good).ok
    bad = validate_lite(p, expected_checksum="0" * 64)
    assert not bad.ok and "checksum không khớp" in bad.reject_reason and bad.checksum == good


def test_unsupported_time_units(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / "u.nc4", time_units="days since 1970-01-01")
    v = validate_lite(p)
    assert not v.ok and "đơn vị thời gian" in v.reject_reason


def test_no_valid_timestamps(tmp_path, make_lite_file):
    # t0 + offset âm lớn → mọi mốc thời gian ≤ 0 (giá trị điền)
    p = make_lite_file(tmp_path / "t0.nc4", t_offset_s=-1e10)
    v = validate_lite(p)
    assert not v.ok and "thời gian" in v.reject_reason


def test_day_in_name_must_overlap_data(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / "d.nc4", day=date(2026, 1, 5))
    assert validate_lite(p, day=date(2026, 1, 5)).ok
    for wrong in (date(2026, 1, 4), date(2026, 1, 6)):
        v = validate_lite(p, day=wrong)
        assert not v.ok and "không thuộc ngày" in v.reject_reason
    assert validate_lite(p).ok  # không truyền day thì không kiểm tra


def test_file_starting_seconds_before_named_day_is_accepted(tmp_path, make_lite_file):
    """Tệp thật như oco2_LtCO2_260103_... bắt đầu 2026-01-02 23:59:59 nhưng gắn nhãn ngày 3."""
    p = make_lite_file(tmp_path / "edge.nc4", day=date(2026, 1, 3), t_offset_s=-3601.0)
    # 01:00 - 3601 s = ngày trước 23:59:59
    v = validate_lite(p, day=date(2026, 1, 3))
    assert v.info.time_start == datetime(2026, 1, 2, 23, 59, 59, tzinfo=UTC)
    assert v.ok
