import os
import tempfile
from typing import Optional, Tuple
import numpy as np
import pandas as pd
from pyproj import Transformer
import rasterio
from rasterio.transform import from_bounds
from scipy.spatial import cKDTree

from .crs_utils import determine_target_crs, transform_bbox_to_metric

def create_idw_geotiff(
    points_df: pd.DataFrame,
    min_lat: float,
    max_lat: float,
    min_lon: float,
    max_lon: float,
    resolution_km: float = 10.0,
    power: float = 2.0,
    k_neighbors: int = 15,
    output_path: Optional[str] = None,
) -> Tuple[str, str, int, int]:
    """
    Interpolates XCO2 sounding points onto a regular metric grid using IDW (Inverse Distance Weighting).
    Outputs a compressed GeoTIFF file in projected CRS (EPSG:3405 or UTM).
    Returns: (output_file_path, crs_str, width, height)
    """
    if points_df.empty or "xco2" not in points_df.columns:
        raise ValueError("points_df must contain non-empty data with 'xco2', 'latitude', 'longitude'")

    target_crs = determine_target_crs(min_lat, max_lat, min_lon, max_lon)
    min_x, min_y, max_x, max_y = transform_bbox_to_metric(min_lat, max_lat, min_lon, max_lon, target_crs)

    # Convert resolution from km to meters
    step_m = max(1000.0, float(resolution_km) * 1000.0)

    # 1. Project input sounding points into metric coordinate system
    transformer = Transformer.from_crs("EPSG:4326", target_crs, always_xy=True)
    pt_lons = points_df["longitude"].to_numpy(dtype=np.float64)
    pt_lats = points_df["latitude"].to_numpy(dtype=np.float64)
    pt_x, pt_y = transformer.transform(pt_lons, pt_lats)
    pt_z = points_df["xco2"].to_numpy(dtype=np.float32)

    # Filter out NaNs or infinite values
    valid_pts = np.isfinite(pt_x) & np.isfinite(pt_y) & np.isfinite(pt_z)
    pt_x, pt_y, pt_z = pt_x[valid_pts], pt_y[valid_pts], pt_z[valid_pts]
    if len(pt_z) == 0:
        raise ValueError("No valid sounding coordinates after metric projection")

    # 2. Build regular 2D metric grid
    grid_x = np.arange(min_x, max_x + step_m, step_m, dtype=np.float64)
    grid_y = np.arange(max_y, min_y - step_m, -step_m, dtype=np.float64)  # top-down for raster
    width = len(grid_x)
    height = len(grid_y)

    mesh_x, mesh_y = np.meshgrid(grid_x, grid_y)
    grid_coords = np.column_stack((mesh_x.ravel(), mesh_y.ravel()))

    # 3. Build spatial cKDTree and query k-nearest neighbors
    tree = cKDTree(np.column_stack((pt_x, pt_y)))
    k = min(k_neighbors, len(pt_z))
    distances, indices = tree.query(grid_coords, k=k)

    # 4. Compute IDW weights in metric units
    # Ensure 2D array for distance computations even when k=1
    if k == 1:
        distances = distances[:, np.newaxis]
        indices = indices[:, np.newaxis]

    # Avoid division by zero: minimum distance of 1.0 meter
    safe_dist = np.maximum(distances, 1.0)
    weights = 1.0 / (safe_dist ** float(power))
    weights_sum = np.sum(weights, axis=1)

    neighbor_z = pt_z[indices]
    weighted_z = np.sum(weights * neighbor_z, axis=1) / np.maximum(weights_sum, 1e-12)

    raster_data = weighted_z.reshape((height, width)).astype(np.float32)

    # 5. Write GeoTIFF with DEFLATE compression
    if output_path is None:
        fd, output_path = tempfile.mkstemp(prefix="co2_idw_", suffix=".tif")
        os.close(fd)

    transform = from_bounds(min_x, min_y, max_x, max_y, width, height)

    with rasterio.open(
        output_path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=1,
        dtype=rasterio.float32,
        crs=target_crs,
        transform=transform,
        nodata=-9999.0,
        compress="deflate",
        tiled=True,
    ) as dst:
        dst.write(raster_data, 1)

    return (output_path, target_crs, width, height)
