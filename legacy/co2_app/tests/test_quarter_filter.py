import pytest
from main import get_parquet_sources, QUARTER_MONTHS_MAP

def test_quarter_months_mapping():
    assert "Q1" in QUARTER_MONTHS_MAP
    assert QUARTER_MONTHS_MAP["Q1"] == ["01", "02", "03"]
    assert QUARTER_MONTHS_MAP["Q2"] == ["04", "05", "06"]
    assert QUARTER_MONTHS_MAP["Q3"] == ["07", "08", "09"]
    assert QUARTER_MONTHS_MAP["Q4"] == ["10", "11", "12"]

    # When month='Q1' or 'q1', get_parquet_sources should query without error
    sources_q1 = get_parquet_sources(satellites=["OCO2"], year=2023, month="Q1")
    assert isinstance(sources_q1, list)

    sources_q1_lower = get_parquet_sources(satellites=["OCO2"], year=2023, month="q1")
    assert isinstance(sources_q1_lower, list)
    assert sources_q1 == sources_q1_lower


@pytest.mark.asyncio
async def test_analytics_stats_with_quarter():
    from httpx import AsyncClient, ASGITransport
    from main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get("/api/co2/stats?year=2023&month=Q1")
    assert response.status_code == 200
    data = response.json()
    assert "total_soundings" in data
    assert "mean_xco2" in data
