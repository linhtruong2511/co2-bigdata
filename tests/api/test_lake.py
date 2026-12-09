"""U1.9 – `co2.api.lake.open_connection`: cấu hình DuckDB đọc sounding.

Phần lớn test không cần Docker (Parquet cục bộ, secret S3 chỉ kiểm cấu hình, không kết nối).
Cần extension `spatial` và `httpfs` đã cài (`install_extensions()`); thiếu thì `open_connection`
báo `LakeError` kèm cách cài, và các test này sẽ fail đúng như vậy.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest

from co2.api import lake
from co2.api.lake import (
    FilterError,
    Lake,
    LakeError,
    build_filters,
    open_connection,
    parse_bbox,
    parse_month,
    sources,
)
from co2.storage.config import S3Settings

S3 = S3Settings(endpoint_url="http://127.0.0.1:8333", access_key="AK", secret_key="SK", region="r1")


def _secret_string(con) -> str:
    rows = con.execute("SELECT secret_string FROM duckdb_secrets()").fetchall()
    assert len(rows) == 1
    return rows[0][0]


@pytest.fixture
def soundings_file(tmp_path):
    """Một tệp GeoParquet cùng dạng với `write_soundings_day`: không có cột lat/lon."""
    gdf = gpd.GeoDataFrame(
        {
            "time": pd.to_datetime(["2026-09-13 06:17:39", "2026-09-13 06:17:40"], utc=True),
            "xco2": np.array([423.5, 424.5], dtype="float32"),
            "sounding_id": np.array([2026091306173931, 2026091306173972], dtype="uint64"),
        },
        geometry=gpd.points_from_xy([106.25, 107.5], [22.5, 21.0]),
        crs="EPSG:4326",
    )
    path = tmp_path / "part-20260913.parquet"
    gdf.to_parquet(path, index=False)
    return path


def test_local_connection_reads_lat_lon_from_geometry(soundings_file):
    con = open_connection()
    rows = con.execute(
        f"SELECT ST_X(geometry), ST_Y(geometry), xco2 FROM read_parquet('{soundings_file.as_posix()}')"
        " ORDER BY time"
    ).fetchall()
    assert rows == [(106.25, 22.5, 423.5), (107.5, 21.0, 424.5)]


def test_time_is_returned_in_utc(soundings_file):
    con = open_connection()
    assert con.execute("SELECT current_setting('TimeZone')").fetchone()[0] == "UTC"
    t = con.execute(
        f"SELECT min(time) FROM read_parquet('{soundings_file.as_posix()}')"
    ).fetchone()[0]
    assert t.utcoffset() == timedelta(0)
    assert (t.year, t.month, t.day, t.hour) == (2026, 9, 13, 6)  # không bị đổi sang giờ máy


def test_extensions_are_never_downloaded_at_runtime():
    con = open_connection()
    for setting in ("autoinstall_known_extensions", "autoload_known_extensions"):
        assert con.execute(f"SELECT current_setting('{setting}')").fetchone()[0] is False


def test_local_connection_has_no_s3_secret():
    con = open_connection()
    assert con.execute("SELECT count(*) FROM duckdb_secrets()").fetchone()[0] == 0


def test_s3_secret_uses_path_style_and_endpoint_from_settings():
    con = open_connection(S3)
    s = _secret_string(con)
    assert "endpoint=127.0.0.1:8333" in s
    assert "url_style=path" in s
    assert "use_ssl=false" in s
    assert "region=r1" in s
    assert "secret=redacted" in s  # khóa bí mật không lộ qua duckdb_secrets()


def test_https_endpoint_turns_tls_on():
    s3 = S3Settings("https://s3.example.org:9000", "AK", "SK", "r1")
    s = _secret_string(open_connection(s3))
    assert "endpoint=s3.example.org:9000" in s
    assert "use_ssl=true" in s


def test_credentials_with_quotes_do_not_break_or_inject():
    s3 = S3Settings("http://127.0.0.1:8333", "AK'); DROP SECRET co2_s3;--", "S'K", "r1")
    con = open_connection(s3)
    assert "key_id=AK'); DROP SECRET co2_s3;--" in _secret_string(con)  # còn nguyên, không bị cắt


@pytest.mark.parametrize(
    "endpoint",
    ["127.0.0.1:8333", "localhost:8333", "ftp://host:1", "http://", "http://host:8333/bucket"],
)
def test_bad_endpoint_is_rejected_without_leaking_credentials(endpoint):
    with pytest.raises(LakeError, match="S3_ENDPOINT_URL") as exc:
        open_connection(S3Settings(endpoint, "AK-VISIBLE", "SK-VISIBLE", "r1"))
    assert "SK-VISIBLE" not in str(exc.value)
    assert "AK-VISIBLE" not in str(exc.value)


def test_missing_extension_raises_clear_error_instead_of_downloading(monkeypatch):
    monkeypatch.setattr(lake, "_SPATIAL", "no_such_extension_xyz")
    with pytest.raises(LakeError, match="no_such_extension_xyz") as exc:
        open_connection()
    assert "install_extensions" in str(exc.value)  # nói cách khắc phục


@pytest.mark.integration
def test_reads_geoparquet_from_real_s3(soundings_file):
    """Đọc qua httpfs + SeaweedFS thật: ghi tệp vào bucket `tmp`, đọc lại bằng DuckDB."""
    from co2.storage import get_filesystem
    from co2.storage.config import Settings

    key = f"tmp/test_lake/{uuid.uuid4().hex}/part-20260913.parquet"
    fs = get_filesystem()
    try:
        fs.put(str(soundings_file), key)
        con = open_connection(Settings.from_env().s3)
        rows = con.execute(
            f"SELECT ST_X(geometry), ST_Y(geometry), sounding_id FROM read_parquet('s3://{key}')"
            " ORDER BY time"
        ).fetchall()
        assert rows == [(106.25, 22.5, 2026091306173931), (107.5, 21.0, 2026091306173972)]
    finally:
        fs.invalidate_cache()
        if fs.exists(key.rsplit("/", 1)[0]):
            fs.rm(key.rsplit("/", 1)[0], recursive=True)


# ---------------------------------------------------------------- U1.10: sources
def test_sources_one_month():
    assert sources("oco2", 2026, 9) == [
        "s3://processed/soundings/source=oco2/year=2026/month=09/part-*.parquet"
    ]
    assert sources("oco2", 2026, "09") == sources("oco2", 2026, 9)


def test_sources_quarter():
    got = sources("oco2", 2026, "q3")  # không phân biệt hoa thường
    assert [g.split("/")[-2] for g in got] == ["month=07", "month=08", "month=09"]


@pytest.mark.parametrize("month", [None, "all", "ALL", ""])
def test_sources_whole_year(month):
    got = sources("oco2", 2025, month)
    assert [g.split("/")[-2] for g in got] == [f"month={m:02d}" for m in range(1, 13)]
    assert all("/year=2025/" in g for g in got)


def test_sources_local_prefix():
    got = sources("oco2", 2026, 1, prefix="C:/data/")
    assert got == ["C:/data/processed/soundings/source=oco2/year=2026/month=01/part-*.parquet"]


@pytest.mark.parametrize("month", [0, 13, "13", "Q5", "abc", True, -1])
def test_sources_bad_month(month):
    with pytest.raises(FilterError):
        sources("oco2", 2026, month)


@pytest.mark.parametrize("source", ["../x", "a/b", "", "a b", "*"])
def test_sources_bad_source_is_rejected(source):
    with pytest.raises(ValueError):
        sources(source, 2026, 1)


def test_parse_month_values():
    assert parse_month(" q4 ") == (10, 11, 12)
    assert parse_month("7") == (7,)
    assert parse_month(12) == (12,)


# ---------------------------------------------------------------- U1.11: build_filters
def test_no_filters_gives_empty_where():
    assert build_filters() == ("", [])
    # bbox phủ cả thế giới: không cần ST_X/ST_Y trên mọi dòng
    assert build_filters((-180, -90, 180, 90)) == ("", [])


def test_bbox_and_xco2_combined():
    where, params = build_filters((100.0, 5.0, 118.0, 25.0), 400.0, 430.0)
    assert where == (
        "WHERE ST_Y(geometry) BETWEEN ? AND ? AND ST_X(geometry) BETWEEN ? AND ?"
        " AND xco2 >= ? AND xco2 <= ?"
    )
    assert params == [5.0, 25.0, 100.0, 118.0, 400.0, 430.0]


def test_only_one_axis_is_filtered_when_other_is_full_range():
    where, params = build_filters((-180, 10, 180, 20))
    assert where == "WHERE ST_Y(geometry) BETWEEN ? AND ?"
    assert params == [10.0, 20.0]


def test_xco2_one_sided():
    assert build_filters(None, min_xco2=410) == ("WHERE xco2 >= ?", [410.0])
    assert build_filters(None, max_xco2=420) == ("WHERE xco2 <= ?", [420.0])


def test_filter_values_never_appear_in_sql_text():
    where, _ = build_filters((100.0, 5.0, 118.0, 25.0), 400.5, 430.5)
    for value in ("100", "118", "400.5", "430.5", "25.0"):
        assert value not in where
    assert where.count("?") == 6


@pytest.mark.parametrize(
    "args",
    [
        ((100, 25, 118, 5), None, None),  # min_lat > max_lat
        ((118, 5, 100, 25), None, None),  # min_lon > max_lon
        ((100, 5, 100, 25), None, None),  # min_lon == max_lon
        ((100, -91, 118, 25), None, None),  # vĩ độ ngoài khoảng
        ((100, 5, 118, 91), None, None),
        ((-181, 5, 118, 25), None, None),  # kinh độ ngoài khoảng
        ((100, 5, 181, 25), None, None),
        ((float("nan"), 5, 118, 25), None, None),
        ((100, 5, float("inf"), 25), None, None),
        (None, 430, 400),  # min_xco2 > max_xco2
        (None, 410, 410),  # bằng nhau
        (None, float("nan"), None),
    ],
)
def test_build_filters_rejects_bad_input(args):
    with pytest.raises(FilterError):
        build_filters(*args)


def test_parse_bbox():
    assert parse_bbox("100, 5,118,25") == (100.0, 5.0, 118.0, 25.0)
    for bad in ("", "1,2,3", "1,2,3,4,5", "a,b,c,d"):
        with pytest.raises(FilterError):
            parse_bbox(bad)


# ---------------------------------------------------------------- Lake: danh mục, resolve, query
def test_lake_needs_exactly_one_location(tmp_path):
    with pytest.raises(ValueError):
        Lake()
    with pytest.raises(ValueError):
        Lake(S3, root=tmp_path)


def test_catalog_lists_only_existing_partitions(soundings):
    lk = Lake(root=soundings.root)
    cat = lk.catalog()
    assert cat.sources() == ["gosat2", "oco2"]
    assert cat.years() == [2026]
    assert cat.timeline() == [("gosat2", 2026, [9]), ("oco2", 2026, [1, 9])]
    assert cat.latest() == ("oco2", 2026, 9)  # hòa (2026, 9): lấy nguồn đứng sau theo chữ cái
    lk.close()


def test_catalog_of_empty_lake(tmp_path):
    lk = Lake(root=tmp_path)
    assert lk.catalog().latest() is None
    assert lk.resolve() == []


def test_resolve_filters_by_source_year_month(lake):
    assert len(lake.resolve()) == 3
    assert len(lake.resolve(["oco2"])) == 2
    assert len(lake.resolve(["oco2"], 2026, "Q1")) == 1
    assert len(lake.resolve(["oco2"], 2026, 9)) == 1
    assert lake.resolve(["oco2"], 2025) == []  # năm không có
    assert lake.resolve(["oco2"], 2026, 5) == []  # tháng không có: không sinh mẫu đường dẫn hỏng
    assert lake.resolve(["no_such_satellite"]) == []
    assert all(p.endswith("/part-*.parquet") for p in lake.resolve())


def test_resolved_patterns_are_readable_by_duckdb(lake):
    # mọi mẫu trả về đều khớp tệp thật, nên truyền cả danh sách không lỗi "No files found"
    (n,) = lake.query("SELECT count(*) FROM read_parquet(?)", [lake.resolve()])[0]
    assert n == 600


def test_catalog_is_cached_until_ttl(soundings):
    now = [1000.0]
    lk = Lake(root=soundings.root, catalog_ttl_s=60, clock=lambda: now[0])
    assert len(lk.catalog().months) == 3
    # thêm một tháng mới vào kho: chưa thấy khi cache còn hạn
    new = soundings.root / "processed/soundings/source=oco2/year=2026/month=10"
    new.mkdir(parents=True)
    (
        soundings.root / "processed/soundings/source=oco2/year=2026/month=09/part-20260902.parquet"
    ).replace(new / "part-20261001.parquet")
    now[0] += 59
    assert len(lk.catalog().months) == 3
    now[0] += 2  # quá 60 s
    assert ("oco2", 2026, 10) in lk.catalog().months
    lk.close()


def test_invalidate_catalog_forces_refresh(soundings):
    lk = Lake(root=soundings.root, catalog_ttl_s=3600)
    first = lk.catalog()
    assert lk.catalog() is first
    lk.invalidate_catalog()
    assert lk.catalog() is not first
    lk.close()


def test_query_missing_files_is_a_lake_error_and_resets_catalog(soundings):
    lk = Lake(root=soundings.root, catalog_ttl_s=3600)
    first = lk.catalog()
    with pytest.raises(LakeError, match="thử lại"):
        lk.query("SELECT count(*) FROM read_parquet(?)", [[f"{lk.prefix}nope/*.parquet"]])
    assert lk.catalog() is not first  # danh mục bị bỏ để lần sau quét lại
    lk.close()


def test_cursor_is_utc_even_when_machine_timezone_is_not(lake):
    """Hồi quy: DuckDB cursor không kế thừa TimeZone của kết nối gốc → `time` lệch giờ máy."""
    lake.query("SET TimeZone = 'Asia/Bangkok'")  # cursor mới sau đó vẫn phải là UTC
    (tz,) = lake.query("SELECT current_setting('TimeZone')")[0]
    assert tz == "UTC"
    (hh,) = lake.query("SELECT strftime(TIMESTAMPTZ '2026-09-13 07:35:52+00', '%H')")[0]
    assert hh == "07"


def test_query_works_from_many_threads(lake):
    from concurrent.futures import ThreadPoolExecutor

    srcs = lake.resolve()

    def count(_):
        return lake.query("SELECT count(*) FROM read_parquet(?)", [srcs])[0][0]

    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(count, range(32))) == {600}


@pytest.mark.integration
def test_lake_on_real_s3_lists_and_queries():
    """Danh mục + truy vấn qua cursor trên SeaweedFS thật (secret S3 phải dùng được ở cursor)."""
    from co2.storage.config import Settings

    lk = Lake(Settings.from_env().s3)
    try:
        cat = lk.catalog()
        if not cat.months:
            pytest.skip("kho S3 chưa có sounding")
        srcs = lk.resolve()
        (n,) = lk.query("SELECT count(*) FROM read_parquet(?)", [srcs])[0]
        assert n > 0
    finally:
        lk.close()
