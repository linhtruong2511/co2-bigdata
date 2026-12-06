import pytest
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_admin_route_unauthenticated_returns_403():
    """Truy cập endpoint admin khi không có cookie session phải trả về 403 Forbidden."""
    res = client.get("/api/co2/admin/check-access")
    assert res.status_code == 403
    assert "quản trị viên" in res.json().get("detail", "").lower()
