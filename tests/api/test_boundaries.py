"""Ranh giới tỉnh/thành và bộ lọc `province` (lọc chính xác theo đa giác, không chỉ bbox).

Đối chiếu độc lập: kiểm điểm-trong-đa-giác bằng shapely trên cùng bảng sounding của fixture `soundings`.
Không cần Docker.
"""

from __future__ import annotations

import json

import numpy as np
import pytest
import shapely
from shapely.geometry import shape

from co2.api import boundaries
from co2.api.analytics import make_filters
from co2.api.lake import FilterError

pytestmark = pytest.mark.anyio

QUANG_NINH = "225"


def _inside(df, code: str):
    geom = shape(_features()[code]["geometry"])
    return df[shapely.contains_xy(geom, df.lon.to_numpy(), df.lat.to_numpy())]


def _features() -> dict[str, dict]:
    return {f["properties"]["code"]: f for f in json.loads(boundaries._raw())["features"]}


def _busiest_province(df) -> str:
    """Tỉnh chứa nhiều sounding nhất của fixture (điểm rải đều AOI nên Quảng Ninh gần như không có)."""
    counts = {code: len(_inside(df, code)) for code in _features()}
    code = max(counts, key=counts.get)
    assert counts[code] >= 3, "fixture quá ít điểm để kiểm thử"
    return code


async def test_provinces_endpoint(make_client):
    async with make_client() as client:
        r = await client.get("/api/v1/boundaries/provinces")
    assert r.status_code == 200
    body = r.json()
    assert len(body["features"]) == 34
    by_code = {f["properties"]["code"]: f["properties"] for f in body["features"]}
    assert by_code[QUANG_NINH]["short_name"] == "Quảng Ninh"
    min_lon, min_lat, max_lon, max_lat = by_code[QUANG_NINH]["bbox"]
    # Khung nhìn Quảng Ninh: không bị kéo xuống Đà Nẵng bởi mảnh gán nhầm của dữ liệu nguồn
    assert 20.5 < min_lat < max_lat < 22.0 and 106.0 < min_lon < max_lon < 108.5


def test_every_province_geometry_is_valid_multipolygon():
    for code, feat in _features().items():
        geom = shape(feat["geometry"])
        assert geom.is_valid and geom.geom_type == "MultiPolygon", code


def test_make_filters_validates_province():
    assert make_filters(province=QUANG_NINH).province == QUANG_NINH
    assert make_filters(province="  ").province is None
    with pytest.raises(FilterError):
        make_filters(province="999")


async def test_stats_and_points_by_province_match_shapely(lake_client, soundings):
    code = _busiest_province(soundings.df)
    sub = _inside(soundings.df, code)

    r = await lake_client.get("/api/v1/stats", params={"province": code})
    assert r.status_code == 200
    body = r.json()
    assert body["total_soundings"] == len(sub)
    assert body["mean_xco2"] == pytest.approx(float(np.mean(sub.xco2.astype("float64"))), abs=0.011)

    r = await lake_client.get("/api/v1/points", params={"province": code, "limit": 1000})
    assert r.json()["total"] == len(sub)


async def test_province_is_stricter_than_its_bbox(lake_client, soundings):
    """Đa giác loại những điểm nằm trong bbox nhưng ngoài ranh giới: chính là lý do không dùng bbox."""
    for code, feat in _features().items():
        min_lon, min_lat, max_lon, max_lat = shape(feat["geometry"]).bounds
        in_box = soundings.df[
            soundings.df.lon.between(min_lon, max_lon) & soundings.df.lat.between(min_lat, max_lat)
        ]
        exact = _inside(soundings.df, code)
        if len(in_box) > len(exact):
            r = await lake_client.get("/api/v1/stats", params={"province": code})
            assert r.json()["total_soundings"] == len(exact) < len(in_box)
            return
    pytest.fail("không tỉnh nào có điểm nằm trong bbox mà ngoài đa giác (fixture không đủ điểm)")


async def test_province_combines_with_disjoint_bbox_gives_zero(lake_client, soundings):
    code = _busiest_province(soundings.df)
    r = await lake_client.get("/api/v1/stats", params={"province": code, "bbox": "0,-10,1,-9"})
    assert r.json()["total_soundings"] == 0


async def test_unknown_province_is_422(lake_client):
    r = await lake_client.get("/api/v1/stats", params={"province": "999"})
    assert r.status_code == 422
