"""Ranh giới hành chính cấp tỉnh/thành (34 đơn vị, 2025) cho bộ lọc không gian của Explorer.

Dữ liệu là ``resources/provinces.geojson`` (sinh bằng ``scripts/build_boundaries.py`` từ shapefile
``data/rg``, đã làm gọn ~220 m). Dùng ở hai nơi:

- ``GET /boundaries/provinces``: FeatureCollection để giao diện vẽ đường biên và căn khung nhìn;
- tham số ``province=<mã>`` của các endpoint sounding: lọc **chính xác theo đa giác** (``ST_Contains`` trong
  DuckDB spatial), có kèm điều kiện bbox để loại sớm phần lớn dòng trước khi kiểm đa giác.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from fastapi import APIRouter
from fastapi.responses import Response
from shapely import to_wkt
from shapely.geometry import shape

router = APIRouter(tags=["boundaries"])

_RESOURCE = "provinces.geojson"


@dataclass(frozen=True)
class Province:
    code: str
    name: str
    short_name: str
    bbox: tuple[
        float, float, float, float
    ]  # (min_lon, min_lat, max_lon, max_lat) của TOÀN BỘ đa giác
    wkt: str


def _raw() -> bytes:
    return resources.files("co2.api").joinpath("resources", _RESOURCE).read_bytes()


@lru_cache(maxsize=1)
def provinces() -> dict[str, Province]:
    out: dict[str, Province] = {}
    for feat in json.loads(_raw())["features"]:
        props = feat["properties"]
        geom = shape(feat["geometry"])
        out[props["code"]] = Province(
            code=props["code"],
            name=props["name"],
            short_name=props["short_name"],
            bbox=tuple(float(v) for v in geom.bounds),  # type: ignore[arg-type]
            wkt=to_wkt(geom, rounding_precision=5),
        )
    return out


def get_province(code: str) -> Province | None:
    return provinces().get(code)


@router.get("/boundaries/provinces", summary="Ranh giới tỉnh/thành (GeoJSON)")
def list_provinces() -> Response:
    """FeatureCollection; ``properties``: ``code``, ``name``, ``short_name``, ``bbox`` (khung nhìn:
    đất liền + đảo gần, không kể quần đảo xa). Giá trị ``code`` dùng làm tham số ``province``."""
    return Response(
        _raw(),
        media_type="application/geo+json",
        headers={"Cache-Control": "private, max-age=86400"},
    )
