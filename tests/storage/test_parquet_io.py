"""Test tích hợp GeoParquet trên S3 thật (bucket tmp)."""

import io
import uuid

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest

from co2.storage import get_filesystem, parquet_io

pytestmark = pytest.mark.integration


@pytest.fixture
def prefix():
    p = f"tmp/test_parquet/{uuid.uuid4().hex}"
    yield p
    fs = get_filesystem()
    fs.invalidate_cache()
    if fs.exists(p):
        fs.rm(p, recursive=True)


def soundings(n=5, x0=105.0, xco2=410.0) -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {
            "time": pd.date_range("2024-01-01", periods=n, freq="h", tz="UTC"),
            "xco2": np.linspace(xco2, xco2 + 1, n).astype("float32"),
            "quality_flag": np.arange(n, dtype="int8"),
            "source": "oco2",
        },
        geometry=gpd.points_from_xy(np.linspace(x0, x0 + 1, n), np.linspace(8, 9, n)),
        crs="EPSG:4326",
    )


def test_roundtrip_keeps_geometry_crs_and_dtypes(prefix):
    gdf = soundings()
    path = f"{prefix}/part-0.parquet"
    assert parquet_io.write_geoparquet(gdf, path) > 0

    back = parquet_io.read_geoparquet(path)
    assert isinstance(back, gpd.GeoDataFrame)
    assert back.crs == gdf.crs
    assert back.geometry.geom_equals(gdf.geometry).all()
    pd.testing.assert_frame_equal(back, gdf)  # cả dtype: float32, int8, datetime64 UTC


def test_file_is_valid_geoparquet(prefix):
    path = f"{prefix}/part-0.parquet"
    parquet_io.write_geoparquet(soundings(), path)
    meta = pq.read_schema(io.BytesIO(get_filesystem().cat_file(path))).metadata
    assert b"geo" in meta  # có metadata GeoParquet → DuckDB/QGIS đọc được hình học


def test_rewrite_same_path_replaces_whole_file(prefix):
    path = f"{prefix}/part-0.parquet"
    parquet_io.write_geoparquet(soundings(n=5), path)
    parquet_io.write_geoparquet(soundings(n=5), path)  # chạy lại y hệt
    assert len(parquet_io.read_geoparquet(path)) == 5  # không nhân đôi

    parquet_io.write_geoparquet(soundings(n=2, xco2=999.0), path)  # ghi đè nội dung mới
    back = parquet_io.read_geoparquet(path)
    assert len(back) == 2 and back["xco2"].min() >= 999.0


def test_read_selected_columns(prefix):
    path = f"{prefix}/part-0.parquet"
    parquet_io.write_geoparquet(soundings(), path)
    back = parquet_io.read_geoparquet(path, columns=["xco2", "geometry"])
    assert list(back.columns) == ["xco2", "geometry"]


def test_read_dir_concatenates_parts(prefix):
    parquet_io.write_geoparquet(soundings(n=3), f"{prefix}/source=oco2/month=01/part-0.parquet")
    parquet_io.write_geoparquet(soundings(n=4), f"{prefix}/source=oco2/month=02/part-0.parquet")
    both = parquet_io.read_geoparquet_dir(f"{prefix}/source=oco2")
    assert len(both) == 7 and both.crs == "EPSG:4326"
    one = parquet_io.read_geoparquet_dir(f"{prefix}/source=oco2/month=02")
    assert len(one) == 4


def test_read_missing_raises(prefix):
    with pytest.raises(FileNotFoundError):
        parquet_io.read_geoparquet(f"{prefix}/khong_co.parquet")
    with pytest.raises(FileNotFoundError):
        parquet_io.read_geoparquet_dir(f"{prefix}/khong_co")


def test_rejects_missing_crs_wrong_type_and_suffix(prefix):
    with pytest.raises(ValueError, match="CRS"):
        parquet_io.write_geoparquet(
            soundings().set_crs(None, allow_override=True), f"{prefix}/a.parquet"
        )
    with pytest.raises(TypeError):
        parquet_io.write_geoparquet(pd.DataFrame({"a": [1]}), f"{prefix}/a.parquet")
    with pytest.raises(ValueError, match="kết thúc"):
        parquet_io.write_geoparquet(soundings(), f"{prefix}/a.csv")
    assert not get_filesystem().exists(prefix)  # lỗi thì không ghi gì


def test_read_dir_rejects_mixed_crs(prefix):
    parquet_io.write_geoparquet(soundings(), f"{prefix}/a.parquet")
    parquet_io.write_geoparquet(soundings().to_crs(3857), f"{prefix}/b.parquet")
    with pytest.raises(ValueError, match="CRS"):
        parquet_io.read_geoparquet_dir(prefix)


def _table() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": pd.date_range("2025-01-01", periods=3, freq="h", tz="UTC"),
            "station_id": "A_KHI",
            "parameter": ["co", "no2", "o3"],
            "value": [1.5, 2.5, 3.5],
            "qc_flag": np.array([0, 1, 2], dtype="int8"),
        }
    )


def test_write_read_parquet_roundtrip_keeps_dtypes(prefix):
    path = f"{prefix}/t.parquet"
    n = parquet_io.write_parquet(_table(), path)
    assert n > 0
    back = parquet_io.read_parquet(path)
    pd.testing.assert_frame_equal(back, _table())
    assert str(back["qc_flag"].dtype) == "int8"
    only = parquet_io.read_parquet(path, columns=["time", "value"])
    assert list(only.columns) == ["time", "value"]


def test_write_parquet_overwrites(prefix):
    path = f"{prefix}/t.parquet"
    parquet_io.write_parquet(_table(), path)
    other = _table().assign(value=[9.0, 9.0, 9.0])
    parquet_io.write_parquet(other, path)
    assert list(parquet_io.read_parquet(path)["value"]) == [9.0, 9.0, 9.0]


def test_read_parquet_missing_raises(prefix):
    with pytest.raises(FileNotFoundError):
        parquet_io.read_parquet(f"{prefix}/khong_co.parquet")


def test_write_parquet_rejects_bad_suffix(prefix):
    with pytest.raises(ValueError):
        parquet_io.write_parquet(_table(), f"{prefix}/t.csv")


def test_parquet_metadata_roundtrip(prefix):
    path = f"{prefix}/meta.parquet"
    assert parquet_io.read_parquet_metadata(path) is None  # chưa có tệp
    parquet_io.write_parquet(_table(), path, metadata={"owner": "7"})
    assert parquet_io.read_parquet_metadata(path)["owner"] == "7"
    assert list(parquet_io.read_parquet(path)["value"]) == list(_table()["value"])
