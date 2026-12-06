from sqlalchemy import (
    Column,
    String,
    Float,
    Integer,
    Boolean,
    DateTime,
    BigInteger,
    ForeignKey,
    Text,
    Index,
)
from sqlalchemy.orm import relationship
from geoalchemy2 import Geometry
from .session import Base

class GroundStation(Base):
    __tablename__ = "co2_ground_stations"

    station_code = Column(String(50), primary_key=True, index=True)
    station_id = Column(String(50), nullable=True)
    station_name = Column(String(255), nullable=False, index=True)
    address = Column(Text, nullable=True)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    status = Column(Integer, default=0, nullable=False)
    has_data = Column(Boolean, default=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=True)
    geom = Column(Geometry(geometry_type="POINT", srid=4326), nullable=True)

    measurements = relationship(
        "StationMeasurement",
        back_populates="station",
        cascade="all, delete-orphan",
        order_by="StationMeasurement.time.desc()"
    )

class StationMeasurement(Base):
    __tablename__ = "co2_station_measurements"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    station_code = Column(
        String(50),
        ForeignKey("co2_ground_stations.station_code", ondelete="CASCADE"),
        index=True,
        nullable=False
    )
    time = Column(DateTime(timezone=True), nullable=False, index=True)

    # Atmospheric & Pollutant Metrics
    co = Column(Float, nullable=True)
    no = Column(Float, nullable=True)
    no2 = Column(Float, nullable=True)
    nox = Column(Float, nullable=True)
    o3 = Column(Float, nullable=True)
    so2 = Column(Float, nullable=True)
    pm1 = Column(Float, nullable=True)
    pm2_5 = Column(Float, nullable=True)
    pm10 = Column(Float, nullable=True)
    tsp = Column(Float, nullable=True)

    # Meteorological Metrics
    temperature = Column(Float, nullable=True)
    humidity = Column(Float, nullable=True)
    pressure = Column(Float, nullable=True)
    wind_speed = Column(Float, nullable=True)
    wind_direction = Column(Float, nullable=True)
    radiation = Column(Float, nullable=True)
    rainfall = Column(Float, nullable=True)

    station = relationship("GroundStation", back_populates="measurements")

    __table_args__ = (
        Index("idx_station_time_lookup", "station_code", "time"),
    )
