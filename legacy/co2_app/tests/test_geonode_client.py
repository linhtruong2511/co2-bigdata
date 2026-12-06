from unittest.mock import MagicMock, patch
import pytest
from publish.geonode_client import upload_to_geonode, check_execution_status

def test_upload_to_geonode_success(tmp_path):
    test_file = tmp_path / "co2_idw_temp123.geojson"
    test_file.write_text('{"type": "FeatureCollection", "features": []}')

    mock_resp = MagicMock()
    mock_resp.status_code = 201
    mock_resp.json.return_value = {"execution_id": "test-uuid-1234"}

    with patch("requests.post", return_value=mock_resp) as mock_post:
        res = upload_to_geonode(
            file_path=str(test_file),
            layer_name="custom_my_layer",
            sessionid="mock-session-123",
            csrftoken="mock-csrf-456",
            display_title="Custom My Title",
        )
        assert res["status"] == "submitted"
        assert res["execution_id"] == "test-uuid-1234"
        assert res["layer_name"] == "custom_my_layer"
        assert res["display_title"] == "Custom My Title"
        assert mock_post.called

        # Verify filename sent in multipart upload matches layer_name
        files_arg = mock_post.call_args[1]["files"]
        assert files_arg["base_file"][0] == "custom_my_layer.geojson"

def test_check_execution_status_running():
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "exec_id": "test-uuid-1234",
        "status": "running",
        "step": "importing_into_geoserver",
        "geonode_resource": None,
        "log": None,
    }

    with patch("requests.get", return_value=mock_resp):
        status_info = check_execution_status("test-uuid-1234", "mock-session", "mock-csrf")
        assert status_info["status"] == "running"
        assert status_info["progress_percent"] == 85
        assert "GeoServer" in status_info["step_message"]

def test_check_execution_status_finished():
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "request": {
            "exec_id": "test-uuid-1234",
            "status": "finished",
            "step": "complete",
            "output_params": {"resources": [{"id": 42, "detail_url": "/catalogue/#/dataset/42"}]},
            "geonode_resource": 42,
            "log": None,
        }
    }

    with patch("requests.get", return_value=mock_resp), patch("requests.patch") as mock_patch:
        status_info = check_execution_status(
            "test-uuid-1234",
            "mock-session",
            "mock-csrf",
            layer_name="test_layer",
            display_title="Bản đồ CO2 Tháng 2",
        )
        assert status_info["status"] == "finished"
        assert status_info["progress_percent"] == 100
        assert status_info["resource_id"] == 42
        assert mock_patch.called
        patch_call = mock_patch.call_args
        assert patch_call[1]["json"] == {"title": "Bản đồ CO2 Tháng 2"}
