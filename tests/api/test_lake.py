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
from co2.api.lake import LakeError, open_connection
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
