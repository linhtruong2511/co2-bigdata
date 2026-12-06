from unittest.mock import patch, MagicMock
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)

def test_publish_unauthenticated():
    # Calling publish without sessionid cookie must fail with 401
    payload = {
        "layer_type": "raster",
        "layer_name": "test_layer",
        "display_title": "Test Title",
        "min_lat": 10.0,
        "max_lat": 20.0,
        "min_lon": 104.0,
        "max_lon": 108.0,
        "resolution_km": 25.0,
    }
    resp = client.post("/api/co2/publish", json=payload)
    assert resp.status_code == 401
    assert "sessionid" in resp.json()["detail"].lower()

def test_publish_raster_success():
    payload = {
        "layer_type": "raster",
        "layer_name": "test_raster",
        "display_title": "Test Raster Title",
        "min_lat": 10.0,
        "max_lat": 20.0,
        "min_lon": 104.0,
        "max_lon": 108.0,
        "resolution_km": 25.0,
        "idw_power": 2.0,
        "idw_k_neighbors": 10,
    }
    cookies = {"sessionid": "mock_session_123", "csrftoken": "mock_csrf_456"}

    sample_df = pd.DataFrame({
        "latitude": [15.0, 16.0],
        "longitude": [106.0, 107.0],
        "xco2": [415.0, 420.0],
        "timestamp": ["2023-05-01 10:00:00", "2023-05-01 10:05:00"],
        "source": ["OCO2", "OCO2"],
        "quality_flag": [0, 0],
    })

    with patch("main.fetch_publish_soundings", return_value=sample_df), \
         patch("main.upload_to_geonode") as mock_upload, \
         patch("main.create_idw_geotiff") as mock_rasterize:
        mock_rasterize.return_value = ("/tmp/mock_raster.tif", "EPSG:3405", 100, 100)
        mock_upload.return_value = {
            "status": "submitted",
            "execution_id": "test-mock-uuid",
            "layer_name": "test_raster",
        }
        resp = client.post("/api/co2/publish", json=payload, cookies=cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["execution_id"] == "test-mock-uuid"
        assert data["layer_name"] == "test_raster"

def test_publish_vector_success():
    payload = {
        "layer_type": "vector",
        "layer_name": "test_vector",
        "display_title": "Test Vector Title",
        "min_lat": 10.0,
        "max_lat": 20.0,
        "min_lon": 104.0,
        "max_lon": 108.0,
        "max_features": 5000,
    }
    cookies = {"sessionid": "mock_session_123", "csrftoken": "mock_csrf_456"}

    sample_df = pd.DataFrame({
        "latitude": [15.0, 16.0],
        "longitude": [106.0, 107.0],
        "xco2": [415.0, 420.0],
        "timestamp": ["2023-05-01 10:00:00", "2023-05-01 10:05:00"],
        "source": ["OCO2", "OCO2"],
        "quality_flag": [0, 0],
    })

    with patch("main.fetch_publish_soundings", return_value=sample_df), \
         patch("main.upload_to_geonode") as mock_upload, \
         patch("main.create_soundings_geojson") as mock_vectorize:
        mock_vectorize.return_value = ("/tmp/mock_vector.geojson", 2)
        mock_upload.return_value = {
            "status": "submitted",
            "execution_id": "vector-mock-uuid",
            "layer_name": "test_vector",
        }
        resp = client.post("/api/co2/publish", json=payload, cookies=cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["execution_id"] == "vector-mock-uuid"
        assert data["layer_name"] == "test_vector"

def test_publish_status():
    cookies = {"sessionid": "mock_session_123", "csrftoken": "mock_csrf_456"}
    with patch("main.check_execution_status") as mock_status:
        mock_status.return_value = {
            "execution_id": "test-mock-uuid",
            "status": "running",
            "progress_percent": 80,
            "step_message": "Đang đăng ký Layer lên GeoServer...",
            "layer_name": "test_raster",
            "dataset_url": "/catalogue/#/dataset/test_raster",
            "wms_url": "http://localhost/geoserver/geonode/wms?...",
            "error": None,
        }
        resp = client.get("/api/co2/publish/status/test-mock-uuid?layer_name=test_raster", cookies=cookies)
        assert resp.status_code == 200
        assert resp.json()["status"] == "running"
        assert resp.json()["progress_percent"] == 80


def test_publish_status_with_display_title():
    cookies = {"sessionid": "mock_session_123", "csrftoken": "mock_csrf_456"}
    with patch("main.check_execution_status") as mock_status:
        mock_status.return_value = {
            "execution_id": "test-mock-uuid",
            "status": "finished",
            "progress_percent": 100,
            "step_message": "Xuất bản thành công lên GeoNode!",
            "layer_name": "test_raster",
            "dataset_url": "/catalogue/#/dataset/test_raster",
            "wms_url": "http://localhost/geoserver/geonode/wms?...",
            "error": None,
        }
        resp = client.get(
            "/api/co2/publish/status/test-mock-uuid?layer_name=test_raster&display_title=Custom+Title",
            cookies=cookies,
        )
        assert resp.status_code == 200
        assert mock_status.called
        assert mock_status.call_args[1]["display_title"] == "Custom Title"
