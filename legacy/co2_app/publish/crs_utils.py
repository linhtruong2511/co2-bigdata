import math
from typing import Tuple
from pyproj import Transformer

def is_vietnam_extent(min_lat: float, max_lat: float, min_lon: float, max_lon: float) -> bool:
    """
    Check if the bounding box primarily overlaps Vietnam national extents
    (approx 6°N - 25°N, 101°E - 112°E).
    """
    return (min_lat >= 6.0 and max_lat <= 25.0 and min_lon >= 101.0 and max_lon <= 112.0)

def determine_target_crs(min_lat: float, max_lat: float, min_lon: float, max_lon: float) -> str:
    """
    Determine target projected CRS:
    - VN-2000 / UTM Zone 48N (EPSG:3405) for Vietnam.
    - WGS 84 / UTM Zone (EPSG:326XX / 327XX) for other regions.
    """
    if is_vietnam_extent(min_lat, max_lat, min_lon, max_lon):
        return "EPSG:3405"
    
    center_lon = (min_lon + max_lon) / 2.0
    center_lat = (min_lat + max_lat) / 2.0
    
    zone = int(math.floor((center_lon + 180.0) / 6.0)) + 1
    zone = max(1, min(60, zone))
    
    if center_lat >= 0:
        return f"EPSG:{32600 + zone}"
    else:
        return f"EPSG:{32700 + zone}"

def transform_bbox_to_metric(
    min_lat: float, max_lat: float, min_lon: float, max_lon: float, target_crs: str
) -> Tuple[float, float, float, float]:
    """
    Transform bounding box corners from EPSG:4326 degrees to target CRS meters.
    Returns (min_x, min_y, max_x, max_y).
    """
    transformer = Transformer.from_crs("EPSG:4326", target_crs, always_xy=True)
    x1, y1 = transformer.transform(min_lon, min_lat)
    x2, y2 = transformer.transform(max_lon, max_lat)
    return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
