import pytest
import httpx
from httpx import AsyncClient
from main import app


def create_test_client():
    if hasattr(httpx, "ASGITransport"):
        return AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    return AsyncClient(app=app, base_url="http://test")


@pytest.mark.asyncio
async def test_get_stations_list():
    async with create_test_client() as client:
        res = await client.get("/api/co2/stations")
        assert res.status_code == 200
        data = res.json()
        assert len(data) >= 120
        qn = next((s for s in data if s["station_code"] == "QN_TNMT_KHIQYE"), None)
        assert qn is not None
        assert qn["has_data"] is True

        # Test search filter
        res_search = await client.get("/api/co2/stations?q=QN_TNMT")
        assert res_search.status_code == 200
        search_data = res_search.json()
        assert any(s["station_code"] == "QN_TNMT_KHIQYE" for s in search_data)

        # Test has_data filter
        res_has_data = await client.get("/api/co2/stations?has_data=true")
        assert res_has_data.status_code == 200
        for s in res_has_data.json():
            assert s["has_data"] is True


@pytest.mark.asyncio
async def test_get_station_detail():
    async with create_test_client() as client:
        res = await client.get("/api/co2/stations/QN_TNMT_KHIQYE")
        assert res.status_code == 200
        data = res.json()
        assert data["station_code"] == "QN_TNMT_KHIQYE"
        assert "co" in data["available_parameters"]

        # 404 for non-existent station
        res_404 = await client.get("/api/co2/stations/NON_EXISTENT_STATION")
        assert res_404.status_code == 404


@pytest.mark.asyncio
async def test_get_station_measurements():
    async with create_test_client() as client:
        res = await client.get("/api/co2/stations/QN_TNMT_KHIQYE/measurements?parameter=co")
        assert res.status_code == 200
        data = res.json()
        assert "kpis" in data
        assert "timeseries" in data
        assert len(data["timeseries"]) > 100
        assert data["kpis"]["mean"] == 41.41
        assert data["kpis"]["min"] == 0.84
        assert data["kpis"]["max"] == 2046.85
        assert data["kpis"]["total_records"] == 6260

        # Test resolution=daily downsampling
        res_daily = await client.get("/api/co2/stations/QN_TNMT_KHIQYE/measurements?parameter=co&resolution=daily")
        assert res_daily.status_code == 200
        data_daily = res_daily.json()
        assert len(data_daily["timeseries"]) < len(data["timeseries"])
        assert len(data_daily["timeseries"]) > 50


@pytest.mark.asyncio
async def test_export_station_csv():
    async with create_test_client() as client:
        res = await client.get("/api/co2/stations/QN_TNMT_KHIQYE/export")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/csv")
        assert "attachment" in res.headers.get("content-disposition", "")
        lines = [line for line in res.text.strip().splitlines() if line]
        assert len(lines) >= 6260
        header = lines[0].split(",")
        assert "time" in header
        assert "co" in header
        assert "temperature" in header

        # 404 for non-existent station export
        res_404 = await client.get("/api/co2/stations/NON_EXISTENT_STATION/export")
        assert res_404.status_code == 404


@pytest.mark.asyncio
async def test_parse_date_param_end_of_day():
    from routes.stations import parse_date_param
    # Plain YYYY-MM-DD with is_end_of_day=True should return 23:59:59.999999
    dt = parse_date_param("2024-12-31", is_end_of_day=True)
    assert dt is not None
    assert dt.hour == 23
    assert dt.minute == 59
    assert dt.second == 59
    assert dt.microsecond == 999999

    # ISO format with time should keep its time
    dt_iso = parse_date_param("2024-12-31T10:15:00", is_end_of_day=True)
    assert dt_iso is not None
    assert dt_iso.hour == 10
    assert dt_iso.minute == 15

    # Query measurements with to_date plain date should include records on that day
    async with create_test_client() as client:
        # First get a measurement time to test with
        res = await client.get("/api/co2/stations/QN_TNMT_KHIQYE/measurements?parameter=co")
        assert res.status_code == 200
        data = res.json()
        assert len(data["timeseries"]) > 0
        sample_item = data["timeseries"][0] # list [time_str, value]
        sample_time = sample_item[0] # e.g. "2024-05-01T14:00:00Z"
        date_part = sample_time[:10]

        res_filtered = await client.get(f"/api/co2/stations/QN_TNMT_KHIQYE/measurements?parameter=co&from_date={date_part}&to_date={date_part}")
        assert res_filtered.status_code == 200
        filtered_data = res_filtered.json()
        assert len(filtered_data["timeseries"]) > 0

