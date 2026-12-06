import os
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from db.models import GroundStation, StationMeasurement
from etl.seed_stations import (
    resolve_csv_path,
    read_stations_csv,
    get_sync_engine,
    run_seed_stations_if_empty,
)


def test_resolve_and_read_stations_csv():
    stations_path = resolve_csv_path(None, "Du_lieu_Tram_Full.csv")
    assert os.path.exists(stations_path)

    df = read_stations_csv(stations_path)
    assert len(df) == 121
    assert "stationCode" in df.columns
    assert "latitude" in df.columns
    assert "longtitude" in df.columns


def test_seed_stations_database_state():
    engine = get_sync_engine()
    with Session(engine) as session:
        # 1. Verify 121 ground stations
        st_count = session.execute(
            select(func.count()).select_from(GroundStation)
        ).scalar()
        assert st_count == 121

        # 2. Verify 6,260 measurements
        m_count = session.execute(
            select(func.count()).select_from(StationMeasurement)
        ).scalar()
        assert m_count == 6260

        # 3. Check active station has_data flag
        station_qn = session.execute(
            select(GroundStation).where(GroundStation.station_code == "QN_TNMT_KHIQYE")
        ).scalar_one_or_none()
        assert station_qn is not None
        assert station_qn.has_data is True

        # 4. Check fallback coordinate handling (LEDU_KHIDNA)
        station_ledu = session.execute(
            select(GroundStation).where(GroundStation.station_code == "LEDU_KHIDNA")
        ).scalar_one_or_none()
        assert station_ledu is not None
        assert station_ledu.longitude == 108.22
        assert station_ledu.latitude == 16.074

        # 5. Check measurement telemetry metrics for QN_TNMT_KHIQYE
        min_co, max_co, count_co = session.execute(
            select(
                func.min(StationMeasurement.co),
                func.max(StationMeasurement.co),
                func.count(StationMeasurement.co),
            ).where(StationMeasurement.station_code == "QN_TNMT_KHIQYE")
        ).first()
        assert count_co == 1650
        assert round(min_co, 2) == 0.84
        assert round(max_co, 2) == 2046.85


def test_seed_stations_if_empty_idempotent(capsys):
    run_seed_stations_if_empty()
    captured = capsys.readouterr()
    assert "already seeded" in captured.out or "Skipping" in captured.out
