import os
import numpy as np
import pandas as pd
import pytest
import rasterio
from publish.rasterizer import create_idw_geotiff

def test_create_idw_geotiff_vietnam():
    # Synthesize 100 sample sounding points across Vietnam (approx 10-20°N, 104-108°E)
    np.random.seed(42)
    lats = np.random.uniform(10.0, 20.0, 100)
    lons = np.random.uniform(104.0, 108.0, 100)
    xco2 = np.random.uniform(410.0, 425.0, 100)
    df = pd.DataFrame({"latitude": lats, "longitude": lons, "xco2": xco2})

    tif_path, crs_str, width, height = create_idw_geotiff(
        points_df=df,
        min_lat=10.0,
        max_lat=20.0,
        min_lon=104.0,
        max_lon=108.0,
        resolution_km=25.0,  # 25km test grid
        power=2.0,
        k_neighbors=10,
    )

    try:
        assert os.path.exists(tif_path)
        assert crs_str == "EPSG:3405"
        assert width > 0
        assert height > 0

        # Read raster metadata and verify values
        with rasterio.open(tif_path) as src:
            assert src.crs.to_string() == "EPSG:3405"
            data = src.read(1)
            assert data.shape == (height, width)
            valid_mask = data != -9999.0
            assert np.any(valid_mask)
            # Values should be within realistic CO2 range
            assert data[valid_mask].min() >= 405.0
            assert data[valid_mask].max() <= 430.0
    finally:
        if os.path.exists(tif_path):
            os.remove(tif_path)
