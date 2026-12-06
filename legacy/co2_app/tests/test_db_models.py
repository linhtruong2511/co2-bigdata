import pytest
from datetime import datetime, timezone
from sqlalchemy import select, delete
from db.session import AsyncSessionLocal, get_db_session, get_async_session
from db.models import GroundStation, StationMeasurement


@pytest.mark.asyncio
async def test_db_session_and_models():
    # 1. Verify session generators match
    assert get_async_session is get_db_session

    async with AsyncSessionLocal() as session:
        # Clean up any test artifacts first
        await session.execute(
            delete(GroundStation).where(GroundStation.station_code == "TEST_STATION_001")
        )
        await session.commit()

        # 2. Insert test station
        station = GroundStation(
            station_code="TEST_STATION_001",
            station_id="TEST-001",
            station_name="Test Research Station",
            address="123 Test Street",
            latitude=21.0285,
            longitude=105.8542,
            status=1,
            has_data=True,
            created_at=datetime.now(timezone.utc),
        )
        session.add(station)
        await session.commit()

        # 3. Insert test measurement
        measurement = StationMeasurement(
            station_code="TEST_STATION_001",
            time=datetime.now(timezone.utc),
            co=0.45,
            pm2_5=22.5,
            temperature=28.4,
            humidity=75.0,
            wind_speed=3.2,
        )
        session.add(measurement)
        await session.commit()

        # 4. Query station with measurements
        stmt = (
            select(GroundStation)
            .where(GroundStation.station_code == "TEST_STATION_001")
        )
        res = await session.execute(stmt)
        queried = res.scalar_one_or_none()
        assert queried is not None
        assert queried.station_name == "Test Research Station"
        assert queried.latitude == 21.0285
        assert queried.longitude == 105.8542

        # 5. Query measurement
        stmt_m = (
            select(StationMeasurement)
            .where(StationMeasurement.station_code == "TEST_STATION_001")
        )
        res_m = await session.execute(stmt_m)
        m_record = res_m.scalar_one_or_none()
        assert m_record is not None
        assert m_record.co == 0.45
        assert m_record.pm2_5 == 22.5
        assert m_record.temperature == 28.4

        # 6. Clean up (cascade delete test)
        await session.delete(queried)
        await session.commit()

        # Verify measurement was cascaded
        res_m_post = await session.execute(stmt_m)
        assert res_m_post.scalar_one_or_none() is None
