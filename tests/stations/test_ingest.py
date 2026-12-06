import pytest

from co2.stations.ingest import (
    PRODUCT_CATALOG,
    PRODUCT_MEASUREMENTS,
    SOURCE,
    classify_csv,
    ingest_stations,
    sanitize_file_name,
)
from co2.storage import file_sha256, get_filesystem, list_raw_files, paths

ROWS = [{"getTime": "2025-01-01T01:00:00", "NO2": "10"}]
CATALOG_NAME = "Du_lieu_Tram_Full_fixed (1).csv"


@pytest.fixture
def source_dir(tmp_path, write_measurement_csv, write_catalog_csv):
    """Thư mục nguồn: 2 CSV số đo, 1 danh mục tên có dấu cách/ngoặc, 1 CSV lạ."""
    write_measurement_csv("A_KHIXQU.csv", ROWS, station="A_KHIXQU")
    write_measurement_csv("B_KHIXQU.csv", ROWS, station="B_KHIXQU")
    write_catalog_csv(
        CATALOG_NAME,
        [
            {
                "stationCode": "A_KHIXQU",
                "stationName": "Quảng Ninh: A (KK)",
                "latitude": "21",
                "longtitude": "107",
            }
        ],
    )
    (tmp_path / "junk.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    return tmp_path


def test_sanitize_file_name():
    assert sanitize_file_name(CATALOG_NAME) == "Du_lieu_Tram_Full_fixed_1.csv"
    assert sanitize_file_name("a  b.csv") == "a_b.csv"
    assert sanitize_file_name("QN_TNMT_KHICLN.csv") == "QN_TNMT_KHICLN.csv"
    with pytest.raises(ValueError):
        sanitize_file_name("!!!")


def test_classify_csv(source_dir, tmp_path):
    assert classify_csv(source_dir / "A_KHIXQU.csv") == PRODUCT_MEASUREMENTS
    assert classify_csv(source_dir / CATALOG_NAME) == PRODUCT_CATALOG
    assert classify_csv(source_dir / "junk.csv") is None
    assert classify_csv(source_dir / "khong_co.csv") is None
    binary = tmp_path / "bin.csv"
    binary.write_bytes(b"\xff\xfe\x00\x01\x02")
    assert classify_csv(binary) is None


@pytest.mark.integration
def test_ingest_registers_and_uploads(source_dir, station_batch, migrated):
    s = ingest_stations(source_dir, batch=station_batch, engine=migrated)
    assert s.n_errors == 0 and s.exit_code == 0 and s.n_new == 3
    assert s.skipped == ("junk.csv",)

    rows = list_raw_files(source=SOURCE, version=station_batch, engine=migrated)
    by_name = {r.file_name: r for r in rows}
    assert set(by_name) == {"A_KHIXQU.csv", "B_KHIXQU.csv", "Du_lieu_Tram_Full_fixed_1.csv"}
    assert {r.product for r in rows if r.file_name.endswith("XQU.csv")} == {PRODUCT_MEASUREMENTS}
    cat = by_name["Du_lieu_Tram_Full_fixed_1.csv"]
    assert cat.product == PRODUCT_CATALOG
    assert cat.version == paths.normalize_version(station_batch)
    assert cat.object_key == f"raw/stations/{station_batch}/Du_lieu_Tram_Full_fixed_1.csv"
    assert cat.time_start is None and cat.status == "REGISTERED"
    assert cat.checksum == file_sha256(source_dir / CATALOG_NAME)

    fs = get_filesystem()
    fs.invalidate_cache()
    assert fs.info(cat.object_key)["size"] == (source_dir / CATALOG_NAME).stat().st_size


@pytest.mark.integration
def test_ingest_is_idempotent(source_dir, station_batch, migrated):
    ingest_stations(source_dir, batch=station_batch, engine=migrated)
    s = ingest_stations(source_dir, batch=station_batch, engine=migrated)
    assert s.n_new == 0 and s.n_errors == 0
    assert all(not r.uploaded and not r.created for r in s.results)
    assert len(list_raw_files(source=SOURCE, version=station_batch, engine=migrated)) == 3


@pytest.mark.integration
def test_changed_content_same_name_reports_error(
    source_dir, station_batch, migrated, write_measurement_csv
):
    ingest_stations(source_dir, batch=station_batch, engine=migrated)
    write_measurement_csv(
        "A_KHIXQU.csv", ROWS + [{"getTime": "2025-01-01T02:00:00", "NO2": "11"}], "A_KHIXQU"
    )
    s = ingest_stations(source_dir, batch=station_batch, engine=migrated)
    assert s.exit_code == 1 and s.n_errors == 1
    bad = next(r for r in s.results if r.error)
    assert "A_KHIXQU.csv" in bad.error and bad.raw_file_id is None
    assert sum(1 for r in s.results if not r.error) == 2


@pytest.mark.integration
def test_sanitized_name_collision_reports_error(
    tmp_path, station_batch, migrated, write_measurement_csv
):
    write_measurement_csv("a b.csv", ROWS, station="S1_KHI")
    write_measurement_csv("a_b.csv", ROWS, station="S2_KHI")
    s = ingest_stations(tmp_path, batch=station_batch, engine=migrated)
    ok = [r for r in s.results if not r.error]
    bad = [r for r in s.results if r.error]
    assert [r.source_name for r in ok] == ["a b.csv"]
    assert [r.source_name for r in bad] == ["a_b.csv"]
    assert "trùng" in bad[0].error


def test_missing_source_dir_raises(tmp_path):
    with pytest.raises(NotADirectoryError):
        ingest_stations(tmp_path / "khong_co", batch="v1")


def test_header_ok_but_body_not_utf8_is_ingested_not_skipped(tmp_path):
    """Tiêu đề ASCII + thân hỏng byte (tệp nhỏ) vẫn là tệp số đo; lỗi để bước process báo."""
    f = tmp_path / "X_KHIXQU.csv"
    f.write_bytes(b"stationId,stationCode,stationName,getTime,NO2\n1,X,x,\xff\xfe,1\n")
    assert classify_csv(f) == PRODUCT_MEASUREMENTS


def test_strict_classify_raises_on_undecodable_header(tmp_path):
    f = tmp_path / "u16.csv"
    f.write_bytes("stationCode,getTime\n".encode("utf-16"))
    assert classify_csv(f) is None
    with pytest.raises(UnicodeDecodeError):
        classify_csv(f, strict=True)


@pytest.mark.integration
def test_undecodable_header_is_error_not_silent_skip(tmp_path, station_batch, migrated):
    (tmp_path / "u16.csv").write_bytes("stationCode,getTime\n".encode("utf-16"))
    s = ingest_stations(tmp_path, batch=station_batch, engine=migrated)
    assert s.exit_code == 1 and s.n_errors == 1 and s.skipped == ()
    assert "UTF-8" in s.results[0].error
