"""
Vùng nghiên cứu / khu vực bất kỳ.

Ba cách chọn vùng (tham số `region` trong mọi API xử lý):
  {"type": "preset",  "name": "ranhgioi_6tinh.shp"}           – ranh giới đã nạp vào inputs/regions/
  {"type": "bbox",    "bbox": [min_lon, min_lat, max_lon, max_lat]}
  {"type": "geojson", "geometry": {...Polygon|MultiPolygon...}} – vùng vẽ trên bản đồ / dán GeoJSON
Không dùng geopandas: đọc shapefile bằng pyshp, kiểm tra điểm-trong-đa-giác bằng matplotlib.path.
"""
import json
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from matplotlib.path import Path

from .paths import input_dir, safe_name

Ring = np.ndarray  # (n, 2) lon, lat


def _signed_area(r: Ring) -> float:
    x, y = r[:, 0], r[:, 1]
    return 0.5 * float(np.sum(x[:-1] * y[1:] - x[1:] * y[:-1]))


class Region:
    def __init__(self, name: str, polygons: List[Tuple[Ring, List[Ring]]], source: Dict[str, Any]):
        self.name = name
        self.polygons = polygons          # [(vành ngoài, [các lỗ])]
        self.source = source
        allpts = np.vstack([p[0] for p in polygons])
        self.bbox = (float(allpts[:, 0].min()), float(allpts[:, 1].min()),
                     float(allpts[:, 0].max()), float(allpts[:, 1].max()))
        self._paths = [(Path(ext), [Path(h) for h in holes]) for ext, holes in polygons]

    def contains(self, lon: Sequence[float], lat: Sequence[float]) -> np.ndarray:
        lon = np.asarray(lon, dtype=float)
        lat = np.asarray(lat, dtype=float)
        out = np.zeros(lon.shape, dtype=bool)
        ok = np.isfinite(lon) & np.isfinite(lat)
        if not ok.any():
            return out
        b = self.bbox
        ok &= (lon >= b[0]) & (lon <= b[2]) & (lat >= b[1]) & (lat <= b[3])
        if not ok.any():
            return out
        allp = np.column_stack([lon[ok], lat[ok]])
        pts, inv = np.unique(np.round(allp, 7), axis=0, return_inverse=True)   # nhiều bản ghi cùng toạ độ trạm
        inside = np.zeros(len(pts), dtype=bool)
        for ext, holes in self._paths:
            ex = ext.get_extents()
            cand = np.where(~inside & (pts[:, 0] >= ex.x0) & (pts[:, 0] <= ex.x1)
                            & (pts[:, 1] >= ex.y0) & (pts[:, 1] <= ex.y1))[0]
            if len(cand) == 0:
                continue
            m = ext.contains_points(pts[cand])
            for h in holes:
                m &= ~h.contains_points(pts[cand])
            inside[cand[m]] = True
        out[ok] = inside[inv.ravel()]
        return out

    def to_geojson(self) -> Dict[str, Any]:
        polys = [[ext.tolist()] + [h.tolist() for h in holes] for ext, holes in self.polygons]
        geom = {"type": "MultiPolygon", "coordinates": polys}
        return {"type": "Feature", "properties": {"name": self.name}, "geometry": geom}

    def describe(self) -> Dict[str, Any]:
        return {"name": self.name, "bbox": [round(v, 5) for v in self.bbox],
                "n_polygons": len(self.polygons), "source": self.source}


# ----------------------------------------------------------------------------
def _close(r: Ring) -> Ring:
    r = np.asarray(r, dtype=float)[:, :2]
    if len(r) and not np.allclose(r[0], r[-1]):
        r = np.vstack([r, r[0]])
    return r


def _from_geojson_geometry(geom: Dict[str, Any]) -> List[Tuple[Ring, List[Ring]]]:
    t = geom.get("type")
    if t == "Feature":
        return _from_geojson_geometry(geom["geometry"])
    if t == "FeatureCollection":
        out = []
        for f in geom["features"]:
            out += _from_geojson_geometry(f["geometry"])
        return out
    if t == "GeometryCollection":
        out = []
        for g in geom["geometries"]:
            out += _from_geojson_geometry(g)
        return out
    if t == "Polygon":
        rings = [_close(r) for r in geom["coordinates"]]
        return [(rings[0], rings[1:])]
    if t == "MultiPolygon":
        out = []
        for poly in geom["coordinates"]:
            rings = [_close(r) for r in poly]
            out.append((rings[0], rings[1:]))
        return out
    raise ValueError(f"GeoJSON không phải vùng (Polygon/MultiPolygon): {t}")


def _transformer_from_prj(prj_path: str):
    if not os.path.exists(prj_path):
        return None
    wkt = open(prj_path, encoding="utf-8", errors="ignore").read().strip()
    if not wkt or wkt.upper().startswith("GEOGCS"):
        return None
    from pyproj import CRS, Transformer
    src = CRS.from_wkt(wkt)
    if src.is_geographic:
        return None
    return Transformer.from_crs(src, CRS.from_epsg(4326), always_xy=True)


def _from_shapefile(shp_path: str) -> List[Tuple[Ring, List[Ring]]]:
    import shapefile  # pyshp
    tr = _transformer_from_prj(os.path.splitext(shp_path)[0] + ".prj")
    polys: List[Tuple[Ring, List[Ring]]] = []
    with shapefile.Reader(shp_path) as rd:
        for shp in rd.iterShapes():
            if shp.shapeType not in (5, 15, 25) or not shp.points:
                continue
            pts = np.asarray(shp.points, dtype=float)
            if tr is not None:
                x, y = tr.transform(pts[:, 0], pts[:, 1])
                pts = np.column_stack([x, y])
            parts = list(shp.parts) + [len(pts)]
            exteriors: List[Ring] = []
            holes: List[Ring] = []
            for a, b in zip(parts[:-1], parts[1:]):
                ring = _close(pts[a:b])
                if len(ring) < 4:
                    continue
                # quy ước shapefile: vành ngoài theo chiều kim đồng hồ (diện tích âm)
                (exteriors if _signed_area(ring) <= 0 else holes).append(ring)
            if not exteriors and holes:          # file không theo quy ước chiều
                exteriors, holes = holes, []
            for e in exteriors:
                pe = Path(e)
                own = [h for h in holes if pe.contains_point(h[0])]
                polys.append((e, own))
    if not polys:
        raise ValueError("Shapefile không chứa đa giác")
    return polys


def list_presets() -> List[Dict[str, Any]]:
    d = input_dir("regions")
    out = []
    for f in sorted(os.listdir(d)):
        low = f.lower()
        if low.endswith(".shp") or low.endswith(".geojson") or low.endswith(".json"):
            item = {"name": f, "format": "shapefile" if low.endswith(".shp") else "geojson"}
            try:
                r = load_region({"type": "preset", "name": f})
                item.update(bbox=r.describe()["bbox"], n_polygons=len(r.polygons), ok=True)
            except Exception as e:  # file lỗi vẫn liệt kê để người dùng biết
                item.update(ok=False, error=str(e))
            out.append(item)
    return out


_CACHE: Dict[Tuple[str, float], Region] = {}


def load_region(spec: Optional[Dict[str, Any]]) -> Optional[Region]:
    """Trả về Region hoặc None (không giới hạn vùng)."""
    if not spec or spec.get("type") in (None, "", "none", "all"):
        return None
    t = spec["type"]
    if t == "bbox":
        x0, y0, x1, y1 = [float(v) for v in spec["bbox"]]
        if x0 >= x1 or y0 >= y1:
            raise ValueError("Khung chữ nhật không hợp lệ (min phải nhỏ hơn max)")
        ring = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]])
        return Region(spec.get("name") or f"Khung [{x0:.3f}, {y0:.3f}, {x1:.3f}, {y1:.3f}]",
                      [(ring, [])], {"type": "bbox", "bbox": [x0, y0, x1, y1]})
    if t == "geojson":
        g = spec.get("geometry")
        if isinstance(g, str):
            g = json.loads(g)
        return Region(spec.get("name") or "Vùng tự chọn", _from_geojson_geometry(g), {"type": "geojson"})
    if t == "preset":
        name = safe_name(spec["name"])
        p = os.path.join(input_dir("regions"), name)
        if not os.path.exists(p):
            raise FileNotFoundError(f"Không tìm thấy ranh giới '{name}' trong inputs/regions/")
        key = (p, os.path.getmtime(p))
        if key not in _CACHE:
            if name.lower().endswith(".shp"):
                polys = _from_shapefile(p)
            else:
                with open(p, encoding="utf-8") as f:
                    polys = _from_geojson_geometry(json.load(f))
            _CACHE[key] = Region(os.path.splitext(name)[0], polys, {"type": "preset", "name": name})
        return _CACHE[key]
    raise ValueError(f"Kiểu vùng không hợp lệ: {t}")
