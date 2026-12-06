import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def test_user_me_unauthenticated_no_cookie():
    """Kiểm tra khi không có cookie sessionid."""
    res = client.get("/api/co2/user/me")
    assert res.status_code == 200
    data = res.json()
    assert data["authenticated"] is False
    assert "Không tìm thấy sessionid cookie" in data["message"]


def test_user_me_authenticated_superuser():
    """Kiểm tra khi có sessionid hợp lệ của Superuser (nhóm admin)."""
    mock_geonode_response = MagicMock()
    mock_geonode_response.status_code = 200
    mock_geonode_response.json.return_value = {
        "sub": "1",
        "name": "GeoNode Admin",
        "given_name": "GeoNode",
        "family_name": "Admin",
        "preferred_username": "admin",
        "email": "admin@example.org",
        "groups": ["admin", "staff"],
        "access_token": "mock-token-xyz",
        "perms": ["view_resourcebase", "change_resourcebase"]
    }

    with patch("requests.get", return_value=mock_geonode_response) as mock_get:
        res = client.get("/api/co2/user/me", cookies={"sessionid": "test-session-123"})
        assert res.status_code == 200
        data = res.json()
        assert data["authenticated"] is True
        user = data["user"]
        assert user["username"] == "admin"
        assert user["is_superuser"] is True
        assert user["is_staff"] is True
        assert user["email"] == "admin@example.org"
        assert user["name"] == "GeoNode Admin"

        # Đảm bảo requests.get gọi đúng endpoint /api/v2/userinfo/
        mock_get.assert_called_once()
        args, kwargs = mock_get.call_args
        assert args[0].endswith("/api/v2/userinfo/")
        assert kwargs["cookies"] == {"sessionid": "test-session-123"}


def test_user_me_authenticated_regular_user():
    """Kiểm tra khi có sessionid hợp lệ của người dùng thông thường (không phải admin)."""
    mock_geonode_response = MagicMock()
    mock_geonode_response.status_code = 200
    mock_geonode_response.json.return_value = {
        "sub": "42",
        "name": "Jane Doe",
        "given_name": "Jane",
        "family_name": "Doe",
        "preferred_username": "janedoe",
        "email": "jane@example.org",
        "groups": ["researchers"],
        "access_token": "mock-token-abc",
        "perms": ["view_resourcebase"]
    }

    with patch("requests.get", return_value=mock_geonode_response):
        res = client.get("/api/co2/user/me", cookies={"sessionid": "valid-user-session"})
        assert res.status_code == 200
        data = res.json()
        assert data["authenticated"] is True
        user = data["user"]
        assert user["username"] == "janedoe"
        assert user["is_superuser"] is False
        assert user["is_staff"] is False
        assert user["email"] == "jane@example.org"


def test_user_me_invalid_or_expired_cookie():
    """Kiểm tra khi cookie hết hạn hoặc không hợp lệ (GeoNode trả 401)."""
    mock_geonode_response = MagicMock()
    mock_geonode_response.status_code = 401

    with patch("requests.get", return_value=mock_geonode_response):
        res = client.get("/api/co2/user/me", cookies={"sessionid": "expired-session-id"})
        assert res.status_code == 200
        data = res.json()
        assert data["authenticated"] is False
        assert data["status_code"] == 401
        assert "Session cookie không hợp lệ" in data["message"]


def test_user_me_geonode_connection_error():
    """Kiểm tra khi container GeoNode không thể kết nối được."""
    with patch("requests.get", side_effect=Exception("Connection refused")):
        res = client.get("/api/co2/user/me", cookies={"sessionid": "session-123"})
        assert res.status_code == 200
        data = res.json()
        assert data["authenticated"] is False
        assert "Lỗi kết nối tới GeoNode" in data["error"]
