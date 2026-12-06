import json
import os
import tempfile
from typing import Optional, Tuple
import pandas as pd

def create_soundings_geojson(
    points_df: pd.DataFrame,
    max_features: int = 25000,
    output_path: Optional[str] = None,
) -> Tuple[str, int]:
    """
    Converts sounding points DataFrame to a valid OGC GeoJSON FeatureCollection file,
    enforcing an upper bound (max_features) to protect PostGIS from exhaustion.
    Returns: (output_file_path, feature_count)
    """
    if points_df.empty:
        raise ValueError("points_df is empty, cannot generate GeoJSON")

    # Apply strict safety bound
    if len(points_df) > max_features:
        step = max(1, len(points_df) // max_features)
        sampled_df = points_df.iloc[::step].head(max_features)
    else:
        sampled_df = points_df

    features = []
    for _, row in sampled_df.iterrows():
        lat = float(row["latitude"])
        lon = float(row["longitude"])
        xco2 = float(row["xco2"])
        timestamp = str(row.get("timestamp", ""))
        source = str(row.get("source", "OCO2"))
        quality_flag = int(row.get("quality_flag", 0))

        feature = {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [round(lon, 6), round(lat, 6)],
            },
            "properties": {
                "xco2": round(xco2, 2),
                "timestamp": timestamp,
                "source": source,
                "quality_flag": quality_flag,
            },
        }
        features.append(feature)

    geojson_dict = {
        "type": "FeatureCollection",
        "features": features,
    }

    if output_path is None:
        fd, output_path = tempfile.mkstemp(prefix="co2_vector_", suffix=".geojson")
        os.close(fd)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(geojson_dict, f, ensure_ascii=False)

    return (output_path, len(features))
