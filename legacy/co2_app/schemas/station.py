"""
Pydantic v2 schemas for Ground Stations and Telemetry Measurements.
"""
from typing import Optional, List, Dict, Tuple, Any
from pydantic import BaseModel, ConfigDict


PARAMETER_METADATA: Dict[str, Dict[str, str]] = {
    "co": {"name": "Carbon Monoxide (CO)", "unit": "µg/m³"},
    "no": {"name": "Nitrogen Oxide (NO)", "unit": "µg/m³"},
    "no2": {"name": "Nitrogen Dioxide (NO2)", "unit": "µg/m³"},
    "nox": {"name": "Nitrogen Oxides (NOx)", "unit": "ppb"},
    "o3": {"name": "Ozone (O3)", "unit": "µg/m³"},
    "so2": {"name": "Sulfur Dioxide (SO2)", "unit": "µg/m³"},
    "pm1": {"name": "Bụi mịn PM1", "unit": "µg/m³"},
    "pm2_5": {"name": "Bụi mịn PM2.5", "unit": "µg/m³"},
    "pm10": {"name": "Bụi mịn PM10", "unit": "µg/m³"},
    "tsp": {"name": "Tổng bụi lơ lửng (TSP)", "unit": "µg/m³"},
    "temperature": {"name": "Nhiệt độ", "unit": "°C"},
    "humidity": {"name": "Độ ẩm", "unit": "%"},
    "pressure": {"name": "Áp suất khí quyển", "unit": "hPa"},
    "wind_speed": {"name": "Tốc độ gió", "unit": "m/s"},
    "wind_direction": {"name": "Hướng gió", "unit": "°"},
    "radiation": {"name": "Bức xạ mặt trời", "unit": "W/m²"},
    "rainfall": {"name": "Lượng mưa", "unit": "mm"},
}


class StationItem(BaseModel):
    station_code: str
    station_id: Optional[str] = None
    station_name: str
    address: Optional[str] = None
    latitude: float
    longitude: float
    status: int = 0
    has_data: bool = False
    records_count: Optional[int] = None
    latest_time: Optional[str] = None
    created_at: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class StationDetailResponse(StationItem):
    available_parameters: List[str] = []
    start_time: Optional[str] = None
    end_time: Optional[str] = None


class ParameterInfo(BaseModel):
    key: str
    name: str
    unit: str


class MeasurementKPIs(BaseModel):
    mean: float
    min: float
    max: float
    stddev: float
    latest: Optional[float] = None
    total_records: int
    start_time: Optional[str] = None
    end_time: Optional[str] = None


class MeasurementSeriesResponse(BaseModel):
    station_code: str
    parameter: ParameterInfo
    kpis: MeasurementKPIs
    timeseries: List[Tuple[str, Optional[float]]]
