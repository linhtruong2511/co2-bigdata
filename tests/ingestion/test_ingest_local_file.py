"""Test `ingest_local_file` (validate → upload RAW → đăng ký) trên Postgres + S3 thật.

Cần `docker compose up -d` trong deploy/. Mỗi test dùng một `version` ngẫu nhiên nên object nằm
dưới `raw/oco2/<version>/` riêng và được xóa sau test (không đụng dữ liệu thật trong bucket raw).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest

from co2.ingestion import ingest_local_file, oco2_day_from_name
from co2.storage import get_filesystem, get_raw_file, list_raw_files
from co2.storage.raw_io import download_file, file_sha256

pytestmark = pytest.mark.integration

DAY = date(2026, 1, 1)
NAME = "oco2_LtCO2_260101_B11300Ar_260529211516s.nc4"


@pytest.fixture
def version():
    v = f"vtest{uuid.uuid4().hex[:8]}"
    yield v
    fs = get_filesystem()
    fs.invalidate_cache()
    if fs.exists(f"raw/oco2/{v}"):
        fs.rm(f"raw/oco2/{v}", recursive=True)


@pytest.fixture
def lite(tmp_path, make_lite_file):
    return make_lite_file(tmp_path / NAME, day=DAY)


def _ingest(path, version, engine, **kw):
    return ingest_local_file(path, version=version, engine=engine, **kw)


def _count(engine, version) -> int:
    return len(list_raw_files(version=version, engine=engine))


def test_oco2_day_from_name():
    assert oco2_day_from_name(NAME) == date(2026, 1, 1)
    for bad in ("foo.nc4", "oco2_LtCO2_261301_x.nc4", "oco3_LtCO2_260101_x.nc4"):
        with pytest.raises(ValueError):
            oco2_day_from_name(bad)


def test_valid_file_is_uploaded_and_registered(lite, version, migrated, tmp_path):
    r = _ingest(lite, version, migrated)
    assert (r.status, r.created, r.uploaded, r.reject_reason) == ("REGISTERED", True, True, None)
    assert r.object_key == f"raw/oco2/{version}/2026/01/01/{NAME}"

    rec = get_raw_file(
        source="oco2", product="OCO2_L2_Lite_FP", version=version, file_name=NAME, engine=migrated
    )
    assert rec.id == r.raw_file_id and rec.status == "REGISTERED"
    assert rec.object_key == r.object_key and rec.checksum == file_sha256(lite)
    assert rec.size_bytes == lite.stat().st_size
    assert rec.time_start == datetime(2026, 1, 1, 1, 0, tzinfo=UTC)

    # Object trên S3 đúng nội dung, tải về so được checksum đã lưu trong danh mục
    out = tmp_path / "back.nc4"
    download_file(rec.object_key, out, expected_checksum=rec.checksum)
    assert out.read_bytes() == lite.read_bytes()


def test_footprint_is_stored(lite, version, migrated):
    r = _ingest(lite, version, migrated)
    with migrated.connect() as conn:
        from sqlalchemy import text

        bounds = conn.execute(
            text(
                "SELECT ST_XMin(footprint), ST_YMin(footprint), ST_XMax(footprint), "
                "ST_YMax(footprint) FROM raw_files WHERE id = :i"
            ),
            {"i": r.raw_file_id},
        ).one()
    assert tuple(bounds) == (102.0, 10.0, 110.0, 24.0)


def test_footprint_is_null_when_no_sounding_in_aoi(tmp_path, make_lite_file, version, migrated):
    p = make_lite_file(tmp_path / NAME, day=DAY, lat=(50.0, 51.0), lon=(0.0, 1.0))
    r = _ingest(p, version, migrated)
    assert r.status == "REGISTERED" and r.info.footprint is None
    with migrated.connect() as conn:
        from sqlalchemy import text

        assert conn.execute(text("SELECT footprint FROM raw_files")).scalar_one() is None


def test_rerun_is_idempotent(lite, version, migrated):
    first = _ingest(lite, version, migrated)
    second = _ingest(lite, version, migrated)
    assert second.raw_file_id == first.raw_file_id
    assert (second.created, second.uploaded) == (False, False)  # không ghi gì thêm
    assert _count(migrated, version) == 1


def test_rerun_restores_missing_object(lite, version, migrated):
    """Dòng danh mục còn nhưng object S3 bị mất → chạy lại tải lại, không sinh dòng trùng."""
    r = _ingest(lite, version, migrated)
    get_filesystem().rm(r.object_key)
    again = _ingest(lite, version, migrated)
    assert again.uploaded and not again.created and _count(migrated, version) == 1
    assert get_filesystem().exists(r.object_key)


def test_crash_after_upload_before_register_recovers(lite, version, migrated, monkeypatch):
    """Dừng sau khi tải lên nhưng trước khi đăng ký: chạy lại đăng ký bình thường."""
    import co2.ingestion.registrar as reg

    def boom(**_):
        raise RuntimeError("giả lập mất kết nối CSDL")

    monkeypatch.setattr(reg, "register_raw_file", boom)
    with pytest.raises(RuntimeError):
        _ingest(lite, version, migrated)
    assert _count(migrated, version) == 0  # không có dòng danh mục trỏ vào object dở dang

    monkeypatch.undo()
    r = _ingest(lite, version, migrated)
    assert r.created and not r.uploaded  # object đã có sẵn cùng nội dung → không tải lại
    assert _count(migrated, version) == 1


def test_corrupt_file_is_registered_as_rejected_without_upload(tmp_path, version, migrated):
    bad = tmp_path / NAME
    bad.write_bytes(b"khong phai hdf5" * 50)
    r = _ingest(bad, version, migrated)
    assert (r.status, r.created, r.uploaded) == ("REJECTED", True, False)
    assert "không mở được tệp" in r.reject_reason

    rec = get_raw_file(
        source="oco2", product="OCO2_L2_Lite_FP", version=version, file_name=NAME, engine=migrated
    )
    assert rec.status == "REJECTED" and rec.reject_reason == r.reject_reason
    assert rec.checksum == file_sha256(bad)
    assert not get_filesystem().exists(r.object_key)  # RAW chỉ chứa tệp hợp lệ

    again = _ingest(bad, version, migrated)  # chạy lại: không thêm dòng
    assert again.raw_file_id == r.raw_file_id and not again.created
    assert _count(migrated, version) == 1


def test_one_bad_file_does_not_block_the_others(tmp_path, make_lite_file, version, migrated):
    good1 = make_lite_file(tmp_path / "a" / "oco2_LtCO2_260101_B1_1s.nc4", day=date(2026, 1, 1))
    bad = tmp_path / "b" / "oco2_LtCO2_260102_B1_1s.nc4"
    bad.parent.mkdir()
    bad.write_bytes(b"xxxx")
    good2 = make_lite_file(tmp_path / "c" / "oco2_LtCO2_260103_B1_1s.nc4", day=date(2026, 1, 3))
    results = [_ingest(p, version, migrated) for p in (good1, bad, good2)]
    assert [r.status for r in results] == ["REGISTERED", "REJECTED", "REGISTERED"]
    assert _count(migrated, version) == 3


def test_fixed_file_replaces_rejected_record(tmp_path, make_lite_file, version, migrated):
    """Tải lần đầu hỏng (REJECTED), tải lại bản đúng cùng tên → nâng lên REGISTERED."""
    p = tmp_path / NAME
    p.write_bytes(b"truncated")
    rejected = _ingest(p, version, migrated)
    assert rejected.status == "REJECTED"

    make_lite_file(p, day=DAY)  # ghi đè bằng bản tốt
    fixed = _ingest(p, version, migrated)
    assert (fixed.status, fixed.created, fixed.uploaded) == ("REGISTERED", True, True)
    assert fixed.raw_file_id == rejected.raw_file_id  # cùng dòng, không sinh dòng mới
    rec = get_raw_file(
        source="oco2", product="OCO2_L2_Lite_FP", version=version, file_name=NAME, engine=migrated
    )
    assert rec.status == "REGISTERED" and rec.reject_reason is None
    assert rec.checksum == file_sha256(p) and rec.time_start is not None
    assert _count(migrated, version) == 1


def test_same_name_different_content_is_refused(lite, tmp_path, make_lite_file, version, migrated):
    """RAW bất biến: cùng tên nhưng nội dung khác → báo lỗi, không ghi đè."""
    first = _ingest(lite, version, migrated)
    other = make_lite_file(tmp_path / "other" / NAME, day=DAY, lat=(10.0, 11.0), lon=(105.0, 106.0))
    with pytest.raises(FileExistsError):
        _ingest(other, version, migrated)
    rec = get_raw_file(
        source="oco2", product="OCO2_L2_Lite_FP", version=version, file_name=NAME, engine=migrated
    )
    assert rec.checksum == file_sha256(lite) and rec.id == first.raw_file_id


def test_corrupt_copy_does_not_overwrite_registered_record(lite, tmp_path, version, migrated):
    ok = _ingest(lite, version, migrated)
    bad = tmp_path / "bad" / NAME
    bad.parent.mkdir()
    bad.write_bytes(b"hong")
    r = _ingest(bad, version, migrated)
    assert r.status == "REJECTED" and r.raw_file_id == ok.raw_file_id and not r.created
    rec = get_raw_file(
        source="oco2", product="OCO2_L2_Lite_FP", version=version, file_name=NAME, engine=migrated
    )
    assert rec.status == "REGISTERED" and rec.checksum == file_sha256(lite)


def test_expected_checksum_mismatch_is_rejected(lite, version, migrated):
    r = _ingest(lite, version, migrated, expected_checksum="0" * 64)
    assert r.status == "REJECTED" and "checksum không khớp" in r.reject_reason
    assert not get_filesystem().exists(r.object_key)


def test_wrong_day_in_name_is_rejected(tmp_path, make_lite_file, version, migrated):
    p = make_lite_file(tmp_path / "oco2_LtCO2_260110_B1_1s.nc4", day=date(2026, 1, 1))
    r = _ingest(p, version, migrated)
    assert r.status == "REJECTED" and "không thuộc ngày" in r.reject_reason


def test_bad_file_name_raises_value_error(tmp_path, make_lite_file, version, migrated):
    p = make_lite_file(tmp_path / "ten_la.nc4", day=DAY)
    with pytest.raises(ValueError, match="OCO-2 Lite"):
        _ingest(p, version, migrated)
    assert _count(migrated, version) == 0


def test_version_is_normalized(lite, version, migrated):
    """`vXXX` và `XXX` là cùng một khóa (không sinh hai dòng)."""
    a = _ingest(lite, version, migrated)
    b = _ingest(lite, version.removeprefix("v"), migrated)
    assert a.raw_file_id == b.raw_file_id and not b.created
    assert a.object_key == b.object_key
