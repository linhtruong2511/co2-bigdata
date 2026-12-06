import pytest
import io
from sqlalchemy.orm import Session
from sqlalchemy import delete
from fastapi.testclient import TestClient

from main import app
from routes.admin import require_admin_user
from db.models import GroundStation
from etl.seed_stations import get_sync_engine

client = TestClient(app)


@pytest.fixture(autouse=True)
def cleanup_test_station():
    """Tự động dọn dẹp các trạm test trước và sau mỗi bài kiểm thử."""
    def _clean():
        engine = get_sync_engine()
        with Session(engine) as session:
            session.execute(delete(GroundStation).where(GroundStation.station_code.in_(["TEST_STATION_999", "TEST"])))
            session.commit()
    _clean()
    yield
    _clean()


def test_get_station_csv_template():
    """Kiểm tra tải file CSV mẫu cho trạm quan trắc."""
    app.dependency_overrides[require_admin_user] = lambda: {"username": "admin", "is_superuser": True}
    try:
        res = client.get("/api/co2/admin/stations/template-csv")
        assert res.status_code == 200
        assert "station_code,time,co,no,no2,nox,o3,so2,pm2_5,pm10,temperature,humidity,pressure,wind_speed,wind_direction,radiation,rainfall" in res.text
    finally:
        app.dependency_overrides.clear()


def test_create_and_update_station():
    """Kiểm tra tạo mới và cập nhật trạm quan trắc."""
    app.dependency_overrides[require_admin_user] = lambda: {"username": "admin", "is_superuser": True}
    test_code = "TEST_STATION_999"
    try:
        # Create
        create_payload = {
            "station_code": test_code,
            "station_name": "Trạm Thử Nghiệm 999",
            "latitude": 21.0285,
            "longitude": 105.8542,
            "address": "Hà Nội, Việt Nam",
            "status": 0
        }
        res_create = client.post("/api/co2/admin/stations", json=create_payload)
        assert res_create.status_code in [200, 400]  # 400 if already exists

        # Update
        update_payload = {
            "station_name": "Trạm Thử Nghiệm 999 Updated",
            "address": "Hà Nội Mới, Việt Nam"
        }
        res_update = client.put(f"/api/co2/admin/stations/{test_code}", json=update_payload)
        assert res_update.status_code == 200
        data = res_update.json()
        assert data["station_name"] == "Trạm Thử Nghiệm 999 Updated"
    finally:
        app.dependency_overrides.clear()


def test_import_measurements_csv():
    """Kiểm tra nạp dữ liệu chuỗi đo đạc trạm từ file CSV."""
    app.dependency_overrides[require_admin_user] = lambda: {"username": "admin", "is_superuser": True}
    try:
        # Đảm bảo trạm tồn tại trước khi nạp
        create_payload = {
            "station_code": "TEST_STATION_999",
            "station_name": "Trạm Thử Nghiệm 999",
            "latitude": 21.0285,
            "longitude": 105.8542,
            "status": 0
        }
        client.post("/api/co2/admin/stations", json=create_payload)

        csv_content = (
            "station_code,time,co,no,no2,nox,o3,so2,pm2_5,pm10,temperature,humidity,pressure,wind_speed,wind_direction,radiation,rainfall\n"
            "TEST_STATION_999,2026-10-25 08:00:00,0.85,12.4,24.1,36.5,45.2,8.1,28.4,55.0,26.5,72.0,1012.3,2.4,135.0,450.0,0.0\n"
        )
        files = {"file": ("test_measurements.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
        res = client.post("/api/co2/admin/stations/measurements/import-csv", files=files)
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "success"
        assert data["imported_records"] == 1
    finally:
        app.dependency_overrides.clear()
