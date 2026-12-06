import pytest
from fastapi.testclient import TestClient
from main import app
from routes.admin import require_admin_user

client = TestClient(app)


def test_get_partitions_with_mocked_admin():
    """Kiểm tra API lấy danh sách phân vùng Parquet."""
    app.dependency_overrides[require_admin_user] = lambda: {"username": "admin", "is_superuser": True}
    try:
        res = client.get("/api/co2/admin/satellite/partitions")
        assert res.status_code == 200
        data = res.json()
        assert isinstance(data, list)
    finally:
        app.dependency_overrides.clear()


def test_verify_satellite_lake_with_mocked_admin():
    """Kiểm tra API quét toàn vẹn Parquet Data Lake."""
    app.dependency_overrides[require_admin_user] = lambda: {"username": "admin", "is_superuser": True}
    try:
        res = client.post("/api/co2/admin/satellite/verify")
        assert res.status_code == 200
        data = res.json()
        assert "status" in data
        assert "total_files" in data
    finally:
        app.dependency_overrides.clear()


def test_parse_granule_partition():
    from etl.batch_ingest import parse_granule_partition
    year, month = parse_granule_partition("oco2_LtCO2_231101_B11100Ar_240110223015s.nc4", "OCO2")
    assert year == "2023"
    assert month == "11"

    year_g, month_g = parse_granule_partition("GOSAT2TFTS220210120_02SWFPV0220000018.h5", "GOSAT2")
    assert year_g == "2021"
    assert month_g == "01"


def test_list_raw_satellite_files_with_mocked_admin():
    """Kiểm tra API quét tệp thô và đối chiếu trạng thái."""
    app.dependency_overrides[require_admin_user] = lambda: {"username": "admin", "is_superuser": True}
    try:
        res = client.get("/api/co2/admin/satellite/raw-files?satellite=OCO2")
        assert res.status_code == 200
        data = res.json()
        assert "total_raw" in data
        assert "unprocessed_count" in data
        assert "imported_count" in data
        assert "files" in data
        assert isinstance(data["files"], list)
    finally:
        app.dependency_overrides.clear()


def test_get_partitions_tree_with_mocked_admin():
    """Kiểm tra API cây phân vùng Parquet 3 tầng."""
    app.dependency_overrides[require_admin_user] = lambda: {"username": "admin", "is_superuser": True}
    try:
        res = client.get("/api/co2/admin/satellite/partitions-tree")
        assert res.status_code == 200
        data = res.json()
        assert isinstance(data, list)
        if data:
            first_year = data[0]
            assert "year" in first_year
            assert "months" in first_year
            assert "total_soundings" in first_year
    finally:
        app.dependency_overrides.clear()


def test_export_no_matching_files_returns_404():
    """Kiểm tra API xuất file trả về 404 thân thiện khi không có file khớp."""
    app.dependency_overrides[require_admin_user] = lambda: {"username": "admin", "is_superuser": True}
    try:
        res = client.get("/api/co2/admin/satellite/export?satellite=OCO2&year=1990&month=12")
        assert res.status_code == 404
        assert "Không tìm thấy" in res.json()["detail"]
    finally:
        app.dependency_overrides.clear()
