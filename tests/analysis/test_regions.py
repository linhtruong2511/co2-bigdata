"""Vùng nghiên cứu (shapely): bbox, GeoJSON, shapefile có lỗ, đổi hệ toạ độ, cache."""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import Polygon

from co2.analysis.paths import input_dir
from co2.analysis.regions import list_presets, load_region


def test_none_means_no_region():
    assert load_region(None) is None
    assert load_region({}) is None
    assert load_region({"type": "all"}) is None


def test_bbox_contains_and_describe():
    r = load_region({"type": "bbox", "bbox": [100, 8, 110, 20]})
    assert r.contains([105, 99, 105], [10, 10, 25]).tolist() == [True, False, False]
    assert r.describe()["bbox"] == [100.0, 8.0, 110.0, 20.0]
    assert r.describe()["n_polygons"] == 1


def test_bbox_invalid():
    with pytest.raises(ValueError, match="không hợp lệ"):
        load_region({"type": "bbox", "bbox": [110, 8, 100, 20]})


def test_contains_ignores_nan_and_keeps_shape():
    r = load_region({"type": "bbox", "bbox": [0, 0, 1, 1]})
    out = r.contains(np.array([0.5, np.nan, 0.5]), np.array([0.5, 0.5, np.nan]))
    assert out.tolist() == [True, False, False]
    assert load_region({"type": "bbox", "bbox": [0, 0, 1, 1]}).contains([], []).shape == (0,)


def test_geojson_with_hole():
    outer = [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]
    hole = [[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]]
    spec = {"type": "geojson", "geometry": {"type": "Polygon", "coordinates": [outer, hole]}}
    r = load_region(spec)
    assert r.contains([1, 5], [1, 5]).tolist() == [True, False]  # điểm trong lỗ nằm ngoài vùng
    ((ext, holes),) = r.polygons
    assert len(ext) == 5 and len(holes) == 1


def test_geojson_feature_collection_and_string_geometry():
    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {},
                "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
            },
            {
                "type": "Feature",
                "properties": {},
                "geometry": {"type": "Polygon", "coordinates": [[[5, 5], [6, 5], [6, 6], [5, 5]]]},
            },
        ],
    }
    r = load_region({"type": "geojson", "geometry": json.dumps(fc)})
    assert r.describe()["n_polygons"] == 2
    assert r.contains([0.9, 5.9], [0.5, 5.5]).tolist() == [True, True]


def test_geojson_rejects_non_polygon():
    with pytest.raises(ValueError, match="không phải vùng"):
        load_region({"type": "geojson", "geometry": {"type": "Point", "coordinates": [0, 0]}})


def test_unknown_type():
    with pytest.raises(ValueError, match="Kiểu vùng"):
        load_region({"type": "xyz"})


def _write_shp(name: str, polygons: list[Polygon], crs: str) -> None:
    gdf = gpd.GeoDataFrame({"id": range(len(polygons))}, geometry=polygons, crs=crs)
    gdf.to_file(input_dir("regions") + f"/{name}")


def test_preset_shapefile_wgs84_and_listing():
    _write_shp("tinh.shp", [Polygon([(100, 10), (102, 10), (102, 12), (100, 12)])], "EPSG:4326")
    r = load_region({"type": "preset", "name": "tinh.shp"})
    assert r.name == "tinh"
    assert r.contains([101, 105], [11, 11]).tolist() == [True, False]
    items = list_presets()
    assert [(i["name"], i["ok"], i["n_polygons"]) for i in items] == [("tinh.shp", True, 1)]
    assert load_region({"type": "preset", "name": "tinh.shp"}) is r  # cache theo mtime


def test_preset_shapefile_projected_is_reprojected():
    # EPSG:3405 = VN-2000 / UTM 48N: một ô 20 km quanh kinh tuyến trung tâm 105°E
    _write_shp(
        "utm.shp",
        [Polygon([(500000, 2000000), (520000, 2000000), (520000, 2020000), (500000, 2020000)])],
        "EPSG:3405",
    )
    r = load_region({"type": "preset", "name": "utm.shp"})
    x0, y0, *_ = r.bbox
    assert 104.9 < x0 < 105.3 and 17.5 < y0 < 18.5  # đã về độ, không còn là mét


def test_preset_missing_and_unsafe_name():
    with pytest.raises(FileNotFoundError):
        load_region({"type": "preset", "name": "none.shp"})
    with pytest.raises(FileNotFoundError):  # `../` bị cắt còn tên tệp, không thoát khỏi thư mục
        load_region({"type": "preset", "name": "../../etc/passwd"})


def test_listing_marks_broken_file():
    with open(input_dir("regions") + "/bad.geojson", "w", encoding="utf-8") as f:
        f.write("{not json")
    (item,) = list_presets()
    assert item["ok"] is False and item["error"]


def test_to_geojson_simplify_keeps_valid_polygon():
    ring = [(np.cos(t), np.sin(t)) for t in np.linspace(0, 2 * np.pi, 400)]
    r = load_region(
        {
            "type": "geojson",
            "geometry": {"type": "Polygon", "coordinates": [[list(p) for p in ring]]},
        }
    )
    full = r.to_geojson()["geometry"]["coordinates"][0][0]
    slim = r.to_geojson(simplify=0.05)["geometry"]["coordinates"][0][0]
    assert len(slim) < len(full)


def test_to_geojson_overlapping_polygons_does_not_raise():
    """Hồi quy (bắt được trên ranh giới tỉnh thật): các đa giác chồng nhau làm MultiPolygon không hợp
    lệ; làm gọn phải xử lý từng đa giác, không dùng hàm topology toàn cục."""
    a = [[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]
    b = [[1, 1], [3, 1], [3, 3], [1, 3], [1, 1]]  # chồng lên a
    r = load_region(
        {"type": "geojson", "geometry": {"type": "MultiPolygon", "coordinates": [[a], [b]]}}
    )
    assert not r.geometry.is_valid
    out = r.to_geojson(simplify=0.01)
    assert len(out["geometry"]["coordinates"]) == 2
    assert r.contains([1.5], [1.5]).tolist() == [True]
