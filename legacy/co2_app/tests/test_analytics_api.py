import pytest
import httpx

BASE_URL = "http://localhost:8001"

@pytest.mark.asyncio
async def test_metadata_endpoint():
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        res = await client.get("/api/co2/metadata")
        assert res.status_code == 200
        data = res.json()
        assert "satellites" in data
        assert "available_years" in data
        assert "timeline" in data
        assert len(data["available_years"]) > 0

@pytest.mark.asyncio
async def test_stats_endpoint():
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        res = await client.get("/api/co2/stats?satellites=OCO2&quality_flag=0")
        assert res.status_code == 200
        data = res.json()
        assert "total_soundings" in data
        assert "mean_xco2" in data
        assert data["total_soundings"] > 0
        assert 390.0 <= data["mean_xco2"] <= 440.0

@pytest.mark.asyncio
async def test_timeseries_endpoint():
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        res = await client.get("/api/co2/timeseries?satellites=OCO2&quality_flag=0")
        assert res.status_code == 200
        data = res.json()
        assert isinstance(data, list)
        assert len(data) > 0
        assert "mean_xco2" in data[0]

@pytest.mark.asyncio
async def test_histogram_endpoint():
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        res = await client.get("/api/co2/histogram?satellites=OCO2&quality_flag=0")
        assert res.status_code == 200
        data = res.json()
        assert isinstance(data, list)
        assert len(data) > 0
        assert "bin_start" in data[0]

@pytest.mark.asyncio
async def test_points_endpoint():
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        res = await client.get("/api/co2/points?satellites=OCO2&year=2023&month=02&quality_flag=0&limit=500")
        assert res.status_code == 200
        data = res.json()
        assert "count" in data
        assert "columns" in data
        assert "data" in data
        assert len(data["data"]) > 0
        assert len(data["data"][0]) == len(data["columns"])

@pytest.mark.asyncio
async def test_histogram_validation():
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        # Test bin_step <= 0 returns 422 Unprocessable Entity
        res_zero = await client.get("/api/co2/histogram?bin_step=0")
        assert res_zero.status_code == 422

        res_neg = await client.get("/api/co2/histogram?bin_step=-1.0")
        assert res_neg.status_code == 422

        # Test min_ppm >= max_ppm returns 400 Bad Request
        res_inv = await client.get("/api/co2/histogram?min_ppm=435&max_ppm=400")
        assert res_inv.status_code == 400
        assert "min_ppm must be less than max_ppm" in res_inv.json()["detail"]

        res_eq = await client.get("/api/co2/histogram?min_ppm=415&max_ppm=415")
        assert res_eq.status_code == 400

@pytest.mark.asyncio
async def test_spatial_bbox_filter():
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15.0) as client:
        # Vietnam / Indochina bounding box: min_lon=102, min_lat=8, max_lon=110, max_lat=24
        bbox_str = "102,8,110,24"
        res_stats = await client.get(f"/api/co2/stats?satellites=OCO2&quality_flag=0&bbox={bbox_str}")
        assert res_stats.status_code == 200
        stats = res_stats.json()
        assert stats["total_soundings"] > 0
        assert stats["total_soundings"] < 8000000  # Strictly bounded subset of global soundings

        res_pts = await client.get(f"/api/co2/points?satellites=OCO2&year=2023&month=02&quality_flag=0&bbox={bbox_str}&limit=20")
        assert res_pts.status_code == 200
        pts_data = res_pts.json()
        assert pts_data["count"] > 0
        lat_idx = pts_data["columns"].index("latitude")
        lon_idx = pts_data["columns"].index("longitude")
        for pt in pts_data["data"]:
            lat = pt[lat_idx]
            lon = pt[lon_idx]
            assert 8.0 <= lat <= 24.0
            assert 102.0 <= lon <= 110.0

@pytest.mark.asyncio
async def test_points_validation():
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        res_limit_zero = await client.get("/api/co2/points?limit=0")
        assert res_limit_zero.status_code == 422
