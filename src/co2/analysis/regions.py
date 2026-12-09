"""
Vùng nghiên cứu / khu vực bất kỳ.

Ba cách chọn vùng (tham số `region` trong mọi API xử lý):
  {"type": "preset",  "name": "ranhgioi_6tinh.shp"}           – ranh giới đã nạp vào inputs/regions/
  {"type": "bbox",    "bbox": [min_lon, min_lat, max_lon, max_lat]}
  {"type": "geojson", "geometry": {...Polygon|MultiPolygon...}} – vùng vẽ trên bản đồ / dán GeoJSON

Khác legacy (pyshp + matplotlib.path): đọc shapefile/GeoJSON bằng geopandas, kiểm tra điểm-trong-đa-giác
bằng shapely 2 (vector hoá, hình học đã `prepare`). Giữ nguyên giao diện `Region`:
`contains`, `bbox`, `name`, `polygons`, `describe`, `to_geojson`.
"""

import json
import os
from collections.abc import Sequence
from typing import Any

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Polygon, mapping, shape

from .paths import input_dir, safe_name

Ring = np.ndarray  # (n, 2) lon, lat


def _polygons_of(geom) -> list[Polygon]:
    """Mọi đa giác con của một hình học (bỏ điểm/đường)."""
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    if hasattr(geom, "geoms"):
        out: list[Polygon] = []
        for g in geom.geoms:
            out += _polygons_of(g)
        return out
    return []


class Region:
    def __init__(self, name: str, polygons: list[Polygon], source: dict[str, Any]):
        if not polygons:
            raise ValueError("Vùng không chứa đa giác")
        self.name = name
        self.source = source
        # Không hợp nhất (union) các đa giác: chỉ cần kiểm tra điểm-trong-vùng, union 34 tỉnh rất chậm.
        self.geometry = MultiPolygon(polygons)
        shapely.prepare(self.geometry)
        self.bbox = tuple(float(v) for v in self.geometry.bounds)

    @property
    def polygons(self) -> list[tuple[Ring, list[Ring]]]:
        """[(vành ngoài, [các lỗ])] – dạng legacy, dùng khi vẽ PNG."""
        return [
            (
                np.asarray(p.exterior.coords, dtype=float)[:, :2],
                [np.asarray(h.coords, dtype=float)[:, :2] for h in p.interiors],
            )
            for p in self.geometry.geoms
        ]

    def contains(self, lon: Sequence[float], lat: Sequence[float]) -> np.ndarray:
        lon = np.asarray(lon, dtype=float)
        lat = np.asarray(lat, dtype=float)
        out = np.zeros(lon.shape, dtype=bool)
        ok = np.isfinite(lon) & np.isfinite(lat)
        if not ok.any():
            return out
        b = self.bbox
        ok &= (lon >= b[0]) & (lon <= b[2]) & (lat >= b[1]) & (lat <= b[3])
        if ok.any():
            out[ok] = shapely.contains_xy(self.geometry, lon[ok], lat[ok])
        return out

    def to_geojson(self, simplify: float | None = None) -> dict[str, Any]:
        """Feature GeoJSON; `simplify` (độ) làm gọn hình để truyền ra trình duyệt."""
        geom = self.geometry
        if simplify:
            # Từng đa giác riêng: các đa giác của vùng (vd 34 tỉnh) chạm/chồng nhau nên MultiPolygon ghép
            # lại KHÔNG hợp lệ, hàm theo topology toàn cục (set_precision, simplify cả khối) sẽ lỗi.
            slim = []
            for p in self.geometry.geoms:
                s = p.simplify(simplify, preserve_topology=True)
                s = shapely.transform(s, lambda c: np.round(c, 5))
                slim += _polygons_of(s)
            geom = MultiPolygon(slim) if slim else self.geometry
        return {"type": "Feature", "properties": {"name": self.name}, "geometry": mapping(geom)}

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "bbox": [round(v, 5) for v in self.bbox],
            "n_polygons": len(self.geometry.geoms),
            "source": self.source,
        }


def _from_geojson_geometry(obj: dict[str, Any]) -> list[Polygon]:
    t = obj.get("type")
    if t == "Feature":
        return _from_geojson_geometry(obj["geometry"])
    if t == "FeatureCollection":
        out: list[Polygon] = []
        for f in obj["features"]:
            out += _from_geojson_geometry(f["geometry"])
        return out
    if t == "GeometryCollection":
        out = []
        for g in obj["geometries"]:
            out += _from_geojson_geometry(g)
        return out
    if t in ("Polygon", "MultiPolygon"):
        return _polygons_of(shape(obj))
    raise ValueError(f"GeoJSON không phải vùng (Polygon/MultiPolygon): {t}")


def _from_file(path: str) -> list[Polygon]:
    """Shapefile / GeoJSON → đa giác WGS84 (hệ VN-2000/UTM được tự chuyển)."""
    gdf = gpd.read_file(path)
    if gdf.crs is not None and not gdf.crs.equals("EPSG:4326"):
        gdf = gdf.to_crs(4326)
    polys: list[Polygon] = []
    for g in gdf.geometry:
        polys += _polygons_of(g)
    if not polys:
        raise ValueError("Tệp không chứa đa giác")
    return polys


def list_presets() -> list[dict[str, Any]]:
    d = input_dir("regions")
    out = []
    for f in sorted(os.listdir(d)):
        low = f.lower()
        if low.endswith((".shp", ".geojson", ".json")):
            item = {"name": f, "format": "shapefile" if low.endswith(".shp") else "geojson"}
            try:
                r = load_region({"type": "preset", "name": f})
                item.update(bbox=r.describe()["bbox"], n_polygons=len(r.geometry.geoms), ok=True)
            except Exception as e:  # noqa: BLE001 – file lỗi vẫn liệt kê để người dùng biết
                item.update(ok=False, error=str(e))
            out.append(item)
    return out


_CACHE: dict[tuple[str, float], Region] = {}


def load_region(spec: dict[str, Any] | None) -> Region | None:
    """Trả về Region hoặc None (không giới hạn vùng)."""
    if not spec or spec.get("type") in (None, "", "none", "all"):
        return None
    t = spec["type"]
    if t == "bbox":
        x0, y0, x1, y1 = (float(v) for v in spec["bbox"])
        if x0 >= x1 or y0 >= y1:
            raise ValueError("Khung chữ nhật không hợp lệ (min phải nhỏ hơn max)")
        box = Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])
        return Region(
            spec.get("name") or f"Khung [{x0:.3f}, {y0:.3f}, {x1:.3f}, {y1:.3f}]",
            [box],
            {"type": "bbox", "bbox": [x0, y0, x1, y1]},
        )
    if t == "geojson":
        g = spec.get("geometry")
        if isinstance(g, str):
            g = json.loads(g)
        return Region(
            spec.get("name") or "Vùng tự chọn", _from_geojson_geometry(g), {"type": "geojson"}
        )
    if t == "preset":
        name = safe_name(spec["name"])
        p = os.path.join(input_dir("regions"), name)
        if not os.path.exists(p):
            raise FileNotFoundError(f"Không tìm thấy ranh giới '{name}' trong inputs/regions/")
        key = (p, os.path.getmtime(p))
        if key not in _CACHE:
            if name.lower().endswith(".shp"):
                polys = _from_file(p)
            else:
                with open(p, encoding="utf-8") as f:
                    polys = _from_geojson_geometry(json.load(f))
            _CACHE[key] = Region(os.path.splitext(name)[0], polys, {"type": "preset", "name": name})
        return _CACHE[key]
    raise ValueError(f"Kiểu vùng không hợp lệ: {t}")
