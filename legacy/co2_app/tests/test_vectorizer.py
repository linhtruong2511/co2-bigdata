import json
import os
import pandas as pd
import pytest
from publish.vectorizer import create_soundings_geojson

def test_create_soundings_geojson():
    df = pd.DataFrame({
        "latitude": [21.0285, 10.8231],
        "longitude": [105.8542, 106.6297],
        "xco2": [418.5, 420.2],
        "timestamp": ["2023-05-14T06:30:00Z", "2023-05-14T06:30:05Z"],
        "source": ["OCO2", "OCO2"],
        "quality_flag": [0, 0],
    })

    geojson_path, count = create_soundings_geojson(df, max_features=25000)
    try:
        assert os.path.exists(geojson_path)
        assert count == 2
        with open(geojson_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            assert data["type"] == "FeatureCollection"
            assert len(data["features"]) == 2
            feat = data["features"][0]
            assert feat["geometry"]["type"] == "Point"
            assert feat["geometry"]["coordinates"] == [105.8542, 21.0285]
            assert feat["properties"]["xco2"] == 418.5
            assert feat["properties"]["source"] == "OCO2"
    finally:
        if os.path.exists(geojson_path):
            os.remove(geojson_path)

def test_create_soundings_geojson_enforces_limit():
    # 100 rows with max_features=20
    df = pd.DataFrame({
        "latitude": [21.0] * 100,
        "longitude": [105.0] * 100,
        "xco2": [415.0] * 100,
        "timestamp": ["2023-01-01"] * 100,
        "source": ["OCO2"] * 100,
        "quality_flag": [0] * 100,
    })
    geojson_path, count = create_soundings_geojson(df, max_features=20)
    try:
        assert count == 20
        with open(geojson_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            assert len(data["features"]) == 20
    finally:
        if os.path.exists(geojson_path):
            os.remove(geojson_path)
