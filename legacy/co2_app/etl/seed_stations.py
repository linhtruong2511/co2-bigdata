"""
ETL Seeding Pipeline for Ground Stations and Telemetry Measurements.
Seeds:
- 121 ground stations from Du_lieu_Tram_Full.csv
- 6,260 hourly telemetry records from QN_TNMT_KHIQYE.csv
into PostgreSQL / PostGIS database (co2_db).
"""

import os
import sys
from typing import Optional, Dict, Any, List
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import create_engine, select, func, delete, update, insert
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert as pg_insert
from geoalchemy2.elements import WKTElement

# Ensure co2_app root directory is in sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

from db.models import GroundStation, StationMeasurement

DATA_DIR = os.getenv("DATA_DIR", "/data")


def get_sync_engine():
    """Build and return a synchronous SQLAlchemy engine using psycopg 3."""
    sync_url = os.getenv("SYNC_DATABASE_URL")
    if not sync_url:
        database_url = os.getenv("DATABASE_URL", "")
        if database_url:
            sync_url = database_url.replace("+asyncpg", "+psycopg")
            if sync_url.startswith("postgresql://"):
                sync_url = sync_url.replace("postgresql://", "postgresql+psycopg://", 1)
        else:
            host = os.getenv("DB_HOST", "db")
            port = os.getenv("DB_PORT", "5432")
            user = os.getenv("POSTGRES_USER", "postgres")
            password = os.getenv("POSTGRES_PASSWORD", "admin")
            dbname = os.getenv("POSTGRES_DB", "co2_db")
            sync_url = f"postgresql+psycopg://{user}:{password}@{host}:{port}/{dbname}"
    else:
        if sync_url.startswith("postgresql://"):
            sync_url = sync_url.replace("postgresql://", "postgresql+psycopg://", 1)
        elif sync_url.startswith("postgresql+asyncpg://"):
            sync_url = sync_url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)

    return create_engine(sync_url, echo=False)


def resolve_csv_path(provided_path: Optional[str], default_filename: str) -> str:
    """Resolve file path inside container or host filesystem."""
    if provided_path and os.path.exists(provided_path):
        return os.path.abspath(provided_path)

    candidates = [
        os.path.join(DATA_DIR, "stations", default_filename),
        os.path.join("/data", "stations", default_filename),
        os.path.join(os.getcwd(), "co2_data", "stations", default_filename),
        os.path.abspath(os.path.join(current_dir, "..", "..", "co2_data", "stations", default_filename)),
        os.path.abspath(os.path.join(parent_dir, "data", "stations", default_filename)),
    ]
    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            return os.path.abspath(candidate)

    raise FileNotFoundError(
        f"Unable to locate '{default_filename}'. Checked paths: {candidates}"
    )


def read_stations_csv(csv_path: str) -> pd.DataFrame:
    """Read Du_lieu_Tram_Full.csv supporting multiple fallback encodings."""
    encodings = ["utf-8", "utf-8-sig", "windows-1258", "cp1258", "latin1"]
    for enc in encodings:
        try:
            df = pd.read_csv(
                csv_path,
                encoding=enc,
                dtype={"stationId": str, "stationCode": str, "stationName": str}
            )
            return df
        except (UnicodeDecodeError, Exception):
            continue
    raise ValueError(f"Could not decode stations CSV '{csv_path}' with supported encodings.")


def run_seed_stations(
    stations_csv_path: Optional[str] = None,
    measurements_csv_path: Optional[str] = None
) -> Dict[str, Any]:
    """
    Ingest 121 stations and 6,260 telemetry records into PostGIS database.
    Idempotent: updates existing stations and replaces measurement data.
    """
    stations_file = resolve_csv_path(stations_csv_path, "Du_lieu_Tram_Full.csv")
    measurements_file = resolve_csv_path(measurements_csv_path, "QN_TNMT_KHIQYE.csv")

    engine = get_sync_engine()

    # 1. Parse and ingest ground stations
    df_stations = read_stations_csv(stations_file)
    station_records = []

    for _, row in df_stations.iterrows():
        code = str(row["stationCode"]).strip()
        raw_lat = row.get("latitude")
        # Notice spelling 'longtitude' in raw CSV header
        raw_lon = row.get("longtitude")

        # Handle missing coordinates safely (e.g. LEDU_KHIDNA at 41 Lê Duẩn, Đà Nẵng)
        if pd.isna(raw_lon):
            if code == "LEDU_KHIDNA":
                lon = 108.220
            else:
                lon = 0.0
        else:
            lon = float(raw_lon)

        lat = float(raw_lat) if pd.notna(raw_lat) else 0.0

        if (pd.notna(raw_lat) and pd.notna(raw_lon)) or (code == "LEDU_KHIDNA"):
            geom = WKTElement(f"POINT({lon} {lat})", srid=4326)
        else:
            geom = None

        created_at_val = None
        if pd.notna(row.get("createdAt")):
            try:
                created_at_val = pd.to_datetime(row["createdAt"]).to_pydatetime()
            except Exception:
                created_at_val = None

        station_records.append({
            "station_code": code,
            "station_id": str(row["stationId"]).strip() if pd.notna(row.get("stationId")) else None,
            "station_name": str(row["stationName"]).strip(),
            "address": str(row["address"]).strip() if pd.notna(row.get("address")) and str(row.get("address")).strip() != "" else None,
            "latitude": lat,
            "longitude": lon,
            "status": int(row["status"]) if pd.notna(row.get("status")) else 0,
            "has_data": False,
            "created_at": created_at_val,
            "geom": geom,
        })

    with Session(engine) as session:
        # Upsert stations
        stmt = pg_insert(GroundStation).values(station_records)
        stmt = stmt.on_conflict_do_update(
            index_elements=["station_code"],
            set_={
                "station_id": stmt.excluded.station_id,
                "station_name": stmt.excluded.station_name,
                "address": stmt.excluded.address,
                "latitude": stmt.excluded.latitude,
                "longitude": stmt.excluded.longitude,
                "status": stmt.excluded.status,
                "created_at": stmt.excluded.created_at,
                "geom": stmt.excluded.geom,
            }
        )
        session.execute(stmt)
        session.commit()

    print(f"Successfully seeded {len(station_records)} ground stations.")

    # 2. Parse and bulk insert measurements for QN_TNMT_KHIQYE
    df_measurements = pd.read_csv(measurements_file, encoding="utf-8-sig")
    df_measurements.columns = df_measurements.columns.str.strip()

    col_map = {
        "CO": "co",
        "NO": "no",
        "NO2": "no2",
        "NOx": "nox",
        "O3": "o3",
        "SO2": "so2",
        "PM-1": "pm1",
        "PM-2-5": "pm2_5",
        "PM-10": "pm10",
        "TSP": "tsp",
        "Nhiệt độ": "temperature",
        "RH": "humidity",
        "Áp suất khí quyển": "pressure",
        "Tốc độ gió": "wind_speed",
        "Hướng gió": "wind_direction",
        "Radiation": "radiation",
        "Lượng mưa": "rainfall",
    }

    measurement_records: List[Dict[str, Any]] = []
    for _, row in df_measurements.iterrows():
        code = str(row.get("stationCode", "QN_TNMT_KHIQYE")).strip()
        dt = pd.to_datetime(row["getTime"])
        if dt.tzinfo is None:
            dt = dt.tz_localize(timezone.utc)

        record = {
            "station_code": code,
            "time": dt.to_pydatetime(),
        }

        for csv_col, db_col in col_map.items():
            if csv_col in row:
                val = pd.to_numeric(row[csv_col], errors="coerce")
                record[db_col] = float(val) if pd.notna(val) else None
            else:
                record[db_col] = None

        measurement_records.append(record)

    with Session(engine) as session:
        # Delete existing measurements for QN_TNMT_KHIQYE to ensure idempotency
        session.execute(
            delete(StationMeasurement).where(StationMeasurement.station_code == "QN_TNMT_KHIQYE")
        )

        # Bulk insert in batches of 1,000 using SQLAlchemy Core
        batch_size = 1000
        for i in range(0, len(measurement_records), batch_size):
            batch = measurement_records[i:i + batch_size]
            session.execute(insert(StationMeasurement), batch)

        # Update has_data flag for station QN_TNMT_KHIQYE
        session.execute(
            update(GroundStation)
            .where(GroundStation.station_code == "QN_TNMT_KHIQYE")
            .values(has_data=True)
        )
        session.commit()

    print(f"Successfully seeded {len(measurement_records)} measurements for station QN_TNMT_KHIQYE.")
    print("Updated has_data flag for active stations.")

    return {
        "stations_seeded": len(station_records),
        "measurements_seeded": len(measurement_records),
    }


def run_seed_stations_if_empty(
    stations_csv_path: Optional[str] = None,
    measurements_csv_path: Optional[str] = None
) -> None:
    """
    Check if ground stations table is empty.
    If count > 0, skips seeding to preserve idempotency.
    If 0, runs full seed pipeline.
    """
    engine = get_sync_engine()
    with Session(engine) as session:
        count = session.execute(select(func.count()).select_from(GroundStation)).scalar()

    if count and count > 0:
        print(f"Ground stations already seeded ({count} stations found). Skipping.")
        return

    run_seed_stations(
        stations_csv_path=stations_csv_path,
        measurements_csv_path=measurements_csv_path
    )


if __name__ == "__main__":
    run_seed_stations()
