"""Tạo ``src/co2/api/resources/provinces.geojson`` từ shapefile địa phận tỉnh (2025).

    python scripts/build_boundaries.py [--src data/rg/DiaPhan_Tinh_2025.shp]

Kết quả được commit vào repo và đóng gói theo package ``co2.api`` (shapefile gốc 18 MB nằm ở ``data/``,
bị .gitignore). Mỗi đối tượng: ``code`` (``maTinh``), ``name`` (tên đầy đủ), ``short_name``, ``bbox``
(min_lon, min_lat, max_lon, max_lat) của phần đất liền + đảo gần, dùng để căn khung nhìn.

Làm gọn *từng đa giác riêng* (các tỉnh chạm/chồng nhau nên MultiPolygon ghép lại không hợp lệ), bỏ đa
giác nhỏ hơn ``--min-area`` (đảo vụn), và bỏ mảnh cách xa phần chính của tỉnh mà lại chạm tỉnh khác (lỗi dữ liệu nguồn: một
mảnh ~5 km² ở đèo Hải Vân bị gán nhầm cho Quảng Ninh).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import geopandas as gpd
from shapely import make_valid, set_precision, union_all
from shapely.geometry import MultiPolygon, mapping
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "co2" / "api" / "resources" / "provinces.geojson"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=ROOT / "data" / "rg" / "DiaPhan_Tinh_2025.shp")
    ap.add_argument("--tolerance", type=float, default=0.002, help="độ (≈220 m)")
    ap.add_argument("--min-area", type=float, default=2e-6, help="độ², dưới ngưỡng thì bỏ")
    a = ap.parse_args()

    gdf = gpd.read_file(a.src).to_crs(4326)
    parts: list[tuple[int, object]] = []  # (chỉ số tỉnh, đa giác)
    for i, geom in enumerate(gdf.geometry):
        for poly in getattr(geom, "geoms", [geom]):
            parts.append((i, poly))

    tree = STRtree([p for _, p in parts])
    main_part = {}  # tỉnh -> đa giác lớn nhất
    for prov, poly in parts:
        if prov not in main_part or poly.area > main_part[prov].area:
            main_part[prov] = poly
    dropped_foreign = 0
    kept: dict[int, list] = {i: [] for i in range(len(gdf))}
    for prov, poly in parts:
        if poly.area < a.min_area:
            continue
        # Mảnh cách xa phần chính của chính tỉnh đó (> 1 độ) mà lại chạm đa giác tỉnh khác → gán nhầm
        # (đảo xa như Hoàng Sa/Trường Sa không chạm tỉnh nào nên được giữ).
        if poly.distance(main_part[prov]) > 1.0 and any(
            parts[int(j)][0] != prov and parts[int(j)][1].intersects(poly) for j in tree.query(poly)
        ):
            dropped_foreign += 1
            continue
        simple = poly.simplify(a.tolerance, preserve_topology=True)
        if not simple.is_empty:
            kept[prov].append(simple)

    features = []
    for i, row in gdf.iterrows():
        polys = kept[i]
        # `bbox` để căn khung nhìn: chỉ phần đất liền + đảo gần (< 1 độ), không kể quần đảo xa
        # (Hoàng Sa, Trường Sa) vì sẽ làm khung ôm cả Biển Đông. Bộ lọc dùng toàn bộ đa giác.
        near = [p for p in polys if p.distance(main_part[i]) <= 1.0] or polys
        minx = min(p.bounds[0] for p in near)
        miny = min(p.bounds[1] for p in near)
        maxx = max(p.bounds[2] for p in near)
        maxy = max(p.bounds[3] for p in near)
        # Hợp các mảnh để MultiPolygon hợp lệ (DuckDB spatial/GEOS cần hình học hợp lệ để kiểm điểm-trong-đa-giác)
        # set_precision làm tròn toạ độ về lưới 1e-5° (≈1 m) mà vẫn giữ hợp lệ (làm tròn chay có thể tự cắt)
        geom = make_valid(set_precision(make_valid(union_all(polys)), 1e-5))
        if geom.geom_type == "GeometryCollection":  # make_valid có thể sinh thêm đường/điểm rời
            geom = MultiPolygon([q for g in geom.geoms for q in getattr(g, "geoms", [g]) if q.geom_type == "Polygon"])
        if geom.geom_type == "Polygon":
            geom = MultiPolygon([geom])
        assert geom.is_valid, row["tenTinh"]
        coords = mapping(geom)["coordinates"]
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "code": str(row["maTinh"]),
                    "name": row["tenTinh"],
                    "short_name": row["TEN_1"],
                    "bbox": [round(v, 5) for v in (minx, miny, maxx, maxy)],
                },
                "geometry": {"type": "MultiPolygon", "coordinates": coords},
            }
        )
    features.sort(key=lambda f: f["properties"]["short_name"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, separators=(",", ":"))
    # làm tròn toạ độ 5 chữ số (≈1 m)
    import re

    text = re.sub(r"(\d+\.\d{5})\d+", r"\1", text)
    OUT.write_text(text, encoding="utf-8")
    print(f"{len(features)} tỉnh, bỏ {dropped_foreign} đa giác gán nhầm, {OUT.stat().st_size / 1024:.0f} KB -> {OUT}")


if __name__ == "__main__":
    main()
