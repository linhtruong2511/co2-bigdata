from datetime import timedelta

import pytest
from sqlalchemy import text

from co2.stations.ingest import ingest_stations
from co2.stations.normalize import MEASUREMENT_COLUMNS, normalize_measurements
from co2.stations.params import StationParams, catalog_hash
from co2.stations.process import process_stations
from co2.storage import get_filesystem, paths
from co2.storage.parquet_io import read_parquet

pytestmark = pytest.mark.integration

ROWS_A = [
    {"getTime": "2025-01-01T01:00:00", "CO": "3500", "NO2": "10"},
    {"getTime": "2025-01-01T02:00:00", "CO": "3600", "NO2": "11"},
    {"getTime": "2025-03-01T01:00:00", "CO": "1.1", "NO2": "12"},
    {"getTime": "2025-03-01T02:00:00", "CO": "1.2", "NO2": "13"},
]
ROWS_B = [{"getTime": "2025-01-01T01:00:00", "NO2": "20"}]


def _cat_row(code):
    return {
        "stationCode": code,
        "stationName": f"Quảng Ninh: {code} (KK)",
        "latitude": "21.0",
        "longtitude": "107.0",
        "status": "0",
    }


@pytest.fixture
def world(tmp_path, write_measurement_csv, write_catalog_csv, station_batch, migrated):
    """Nguồn đã `ingest`: danh mục A,B,C; số đo của A, B và U (U không có trong danh mục)."""
    write_catalog_csv(
        "Du_lieu_Tram_test.csv", [_cat_row(c) for c in ("A_KHIXQU", "B_KHIXQU", "C_KHIXQU")]
    )
    write_measurement_csv("A_KHIXQU.csv", ROWS_A, station="A_KHIXQU")
    write_measurement_csv("B_KHIXQU.csv", ROWS_B, station="B_KHIXQU")
    write_measurement_csv("U_KHIXQU.csv", ROWS_B, station="U_KHIXQU")
    ingest_stations(tmp_path, batch=station_batch, engine=migrated)

    class W:
        src = tmp_path
        batch = station_batch
        engine = migrated
        prefix = f"processed/_test_{station_batch}"

        @classmethod
        def run(cls, **kw):
            return process_stations(batch=cls.batch, prefix=cls.prefix, engine=cls.engine, **kw)

        @classmethod
        def pq(cls, code):
            return f"{cls.prefix}{paths.station_measurements_of(code)[len('processed') :]}"

        @classmethod
        def sql(cls, q):
            with cls.engine.connect() as c:
                return c.execute(text(q)).all()

    return W


def test_process_writes_parquet_and_catalog(world):
    s = world.run()
    assert s.n_ok == 4 and s.n_errors == 0 and s.exit_code == 0
    assert s.stations_upserted == 3
    assert s.unknown_stations == ("U_KHIXQU",)

    expected, stats = normalize_measurements(world.src / "A_KHIXQU.csv")
    got = read_parquet(world.pq("A_KHIXQU"))
    assert list(got.columns) == MEASUREMENT_COLUMNS
    assert got.equals(expected)
    assert len(read_parquet(world.pq("U_KHIXQU"))) == 1  # trạm lạ vẫn được ghi

    st = {r[0]: r[1] for r in world.sql("SELECT station_code, has_measurements FROM stations")}
    assert st == {"A_KHIXQU": True, "B_KHIXQU": True, "C_KHIXQU": False}

    runs = world.sql(
        "SELECT f.file_name, r.status, r.params_hash, r.n_total, r.n_qc "
        "FROM processing_runs r JOIN raw_files f ON f.id = r.raw_file_id WHERE r.stage = 'station'"
    )
    assert len(runs) == 4
    assert {r[1] for r in runs} == {"OK"}
    assert {r[2] for r in runs} == {StationParams().hash(), catalog_hash()}
    a = next(r for r in runs if r[0] == "A_KHIXQU.csv")
    assert a[3] == len(expected) and a[4] == int((expected["qc_flag"] == 0).sum())
    assert stats.n_unit_fixed == 2


def test_rerun_skips_everything_and_force_reprocesses(world):
    world.run()
    s2 = world.run()
    assert {r.status for r in s2.results} == {"SKIPPED"}
    assert world.sql("SELECT count(*) FROM processing_runs")[0][0] == 4
    s3 = world.run(force=True)  # --force xử lý lại số đo, KHÔNG nạp lại danh mục
    assert {r.status for r in s3.results if r.kind == "measurements"} == {"OK"}
    assert {r.status for r in s3.results if r.kind == "catalog"} == {"SKIPPED"}
    assert world.sql("SELECT count(*) FROM processing_runs")[0][0] == 7


def test_changed_params_reprocess(world):
    world.run()
    before = read_parquet(world.pq("B_KHIXQU"))["time"].iloc[0]
    s = world.run(params=StationParams(tz="UTC"))
    assert s.n_ok == 3 and s.n_skipped == 1  # 3 tệp số đo; danh mục không đổi
    after = read_parquet(world.pq("B_KHIXQU"))["time"].iloc[0]
    assert after - before == timedelta(hours=7)


def test_empty_csv_ok_without_parquet(world, write_measurement_csv, station_batch):
    write_measurement_csv("E_KHIXQU.csv", [], station="E_KHIXQU")
    ingest_stations(world.src, batch=station_batch, engine=world.engine)
    s = world.run()
    r = next(x for x in s.results if x.file_name == "E_KHIXQU.csv")
    assert r.status == "OK" and r.n_rows == 0
    fs = get_filesystem()
    fs.invalidate_cache()
    assert not fs.exists(world.pq("E_KHIXQU"))
    assert "E_KHIXQU" not in {x[0] for x in world.sql("SELECT station_code FROM stations")}


def test_undecodable_file_isolated(world, station_batch):
    good = "".join(f"1,X_KHIXQU,x,2025-01-01T{h:02d}:00:00,5\n" for h in range(24)) * 400
    bad = b"stationId,stationCode,stationName,getTime,NO2\n" + good.encode() + b"1,X,x,\xff\xfe,1\n"
    (world.src / "X_KHIXQU.csv").write_bytes(bad)
    ingest_stations(world.src, batch=station_batch, engine=world.engine)

    s = world.run()
    x = next(r for r in s.results if r.file_name == "X_KHIXQU.csv")
    assert x.status == "ERROR" and x.error
    assert s.n_ok == 4 and s.n_errors == 1 and s.exit_code == 1
    runs = world.sql(
        "SELECT r.status FROM processing_runs r JOIN raw_files f ON f.id = r.raw_file_id "
        "WHERE f.file_name = 'X_KHIXQU.csv'"
    )
    assert runs == [("ERROR",)]

    s2 = world.run()  # tệp lỗi được thử lại, tệp đã OK thì bỏ qua
    assert next(r for r in s2.results if r.file_name == "X_KHIXQU.csv").status == "ERROR"
    assert s2.n_skipped == 4


def test_duplicate_station_in_run_errors(world, write_measurement_csv, station_batch):
    write_measurement_csv("A1_KHIXQU.csv", ROWS_B, station="D_KHIXQU")
    write_measurement_csv("A2_KHIXQU.csv", ROWS_A, station="D_KHIXQU")
    ingest_stations(world.src, batch=station_batch, engine=world.engine)
    s = world.run()
    first = next(r for r in s.results if r.file_name == "A1_KHIXQU.csv")
    second = next(r for r in s.results if r.file_name == "A2_KHIXQU.csv")
    assert first.status == "OK" and second.status == "ERROR"
    assert "D_KHIXQU" in second.error and "A1_KHIXQU.csv" in second.error
    expected, _ = normalize_measurements(world.src / "A1_KHIXQU.csv")
    assert read_parquet(world.pq("D_KHIXQU")).equals(expected)


def test_has_measurements_self_heals_when_all_skipped(world):
    world.run()
    world.sql("SELECT 1")  # (kết nối thử)
    with world.engine.begin() as c:
        c.execute(text("UPDATE stations SET has_measurements = false"))
    s = world.run()  # mọi tệp SKIPPED nhưng cờ được đặt lại theo Parquet đang có
    assert s.n_skipped == 4
    st = {r[0]: r[1] for r in world.sql("SELECT station_code, has_measurements FROM stations")}
    assert st == {"A_KHIXQU": True, "B_KHIXQU": True, "C_KHIXQU": False}
    assert s.unknown_stations == ("U_KHIXQU",)


def test_second_run_does_not_overwrite_other_files_station(
    world, write_measurement_csv, station_batch
):
    """C1: hai tệp cùng mã trạm; chạy lại (kể cả --force) không được để tệp sau ghi đè tệp đầu."""
    write_measurement_csv("A1_KHIXQU.csv", ROWS_B, station="D_KHIXQU")
    write_measurement_csv("A2_KHIXQU.csv", ROWS_A, station="D_KHIXQU")
    ingest_stations(world.src, batch=station_batch, engine=world.engine)
    expected, _ = normalize_measurements(world.src / "A1_KHIXQU.csv")
    for kw in ({}, {}, {"force": True}):
        s = world.run(**kw)
        a2 = next(r for r in s.results if r.file_name == "A2_KHIXQU.csv")
        assert a2.status == "ERROR" and "A1_KHIXQU.csv" in a2.error, kw
        assert read_parquet(world.pq("D_KHIXQU")).equals(expected), kw


def test_all_bad_time_format_is_error_not_silent_ok(world, tmp_path, station_batch):
    """I2: toàn bộ getTime sai định dạng → ERROR (không phải OK với 0 dòng)."""
    (tmp_path / "T_KHIXQU.csv").write_text(
        "stationId,stationCode,stationName,getTime,NO2\n"
        "1,T_KHIXQU,t,2025-01-01 01:00:00,5\n1,T_KHIXQU,t,2025-01-01 02:00:00,6\n",
        encoding="utf-8",
    )
    ingest_stations(world.src, batch=station_batch, engine=world.engine)
    s = world.run()
    t = next(r for r in s.results if r.file_name == "T_KHIXQU.csv")
    assert t.status == "ERROR" and "getTime" in t.error and s.exit_code == 1


def test_warnings_surface_in_summary(world, write_measurement_csv, station_batch):
    """I2: dòng sai giờ và cột lạ được báo ở kết quả và ở format()."""
    rows = ROWS_B + [{"getTime": "khong-phai-gio", "NO2": "1", "Wind Spd (sai)": "9"}]
    write_measurement_csv("W_KHIXQU.csv", rows, station="W_KHIXQU")
    ingest_stations(world.src, batch=station_batch, engine=world.engine)
    s = world.run()
    w = next(r for r in s.results if r.file_name == "W_KHIXQU.csv")
    assert w.status == "OK" and any("getTime" in x for x in w.warnings)
    assert any("Wind Spd (sai)" in x for x in w.warnings)
    assert "Wind Spd (sai)" in s.format()


def test_changed_params_do_not_reupsert_catalog(world):
    """I4: đổi tham số số đo (hoặc --force) không ghi đè chỉnh sửa danh mục (UI)."""
    world.run()
    with world.engine.begin() as c:
        c.execute(text("UPDATE stations SET name = 'Tên sửa tay' WHERE station_code = 'A_KHIXQU'"))
    s = world.run(params=StationParams(rules_version="9"), force=True)
    cat = next(r for r in s.results if r.kind == "catalog")
    assert cat.status == "SKIPPED"
    assert world.sql("SELECT name FROM stations WHERE station_code = 'A_KHIXQU'") == [
        ("Tên sửa tay",)
    ]
