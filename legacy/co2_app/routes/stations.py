"""
Ground Stations & Telemetry Measurements Router.
Provides endpoints for station discovery, metadata inspection,
spatiotemporal measurement time-series with KPI analytics, and CSV streaming export.
"""

import io
import csv
from typing import Optional, List, Dict, Tuple, Any
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session, AsyncSessionLocal
from db.models import GroundStation, StationMeasurement
from schemas.station import (
    StationItem,
    StationDetailResponse,
    ParameterInfo,
    MeasurementKPIs,
    MeasurementSeriesResponse,
    PARAMETER_METADATA,
)

router = APIRouter()

PARAM_ALIAS_MAP: Dict[str, str] = {
    "co": "co",
    "no": "no",
    "no2": "no2",
    "nox": "nox",
    "o3": "o3",
    "so2": "so2",
    "pm1": "pm1",
    "pm-1": "pm1",
    "pm_1": "pm1",
    "pm2_5": "pm2_5",
    "pm-2-5": "pm2_5",
    "pm2.5": "pm2_5",
    "pm-2.5": "pm2_5",
    "pm_2_5": "pm2_5",
    "pm10": "pm10",
    "pm-10": "pm10",
    "pm_10": "pm10",
    "tsp": "tsp",
    "temperature": "temperature",
    "temp": "temperature",
    "nhiet_do": "temperature",
    "humidity": "humidity",
    "rh": "humidity",
    "do_am": "humidity",
    "pressure": "pressure",
    "ap_suat": "pressure",
    "wind_speed": "wind_speed",
    "toc_do_gio": "wind_speed",
    "wind_direction": "wind_direction",
    "huong_gio": "wind_direction",
    "radiation": "radiation",
    "buc_xa": "radiation",
    "rainfall": "rainfall",
    "luong_mua": "rainfall",
}


def normalize_param_key(raw_param: str) -> Optional[str]:
    """Normalize input parameter name to standard column name."""
    clean = raw_param.strip().lower()
    return PARAM_ALIAS_MAP.get(clean)


def parse_date_param(val: Optional[str], is_end_of_day: bool = False) -> Optional[datetime]:
    """Parse ISO or YYYY-MM-DD date parameter into timezone-aware datetime."""
    if not val:
        return None
    cleaned = val.strip()
    try:
        dt = datetime.fromisoformat(cleaned)
        if is_end_of_day and len(cleaned) <= 10:
            dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    except ValueError:
        try:
            dt = datetime.strptime(cleaned, "%Y-%m-%d")
            if is_end_of_day:
                dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid date format '{cleaned}'. Use ISO format (e.g. '2025-01-01' or '2025-01-01T00:00:00Z')"
            )

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


@router.get("", response_model=List[StationItem])
@router.get("/", response_model=List[StationItem], include_in_schema=False)
async def list_stations(
    q: Optional[str] = Query(None, description="Search by station code, name, or address"),
    status: Optional[int] = Query(None, description="Filter by status (e.g. 0=active)"),
    has_data: Optional[bool] = Query(None, description="Filter by whether station has measurements"),
    session: AsyncSession = Depends(get_db_session)
) -> List[StationItem]:
    """
    List all ground monitoring stations with optional search filtering and data status.
    """
    subq = (
        select(
            StationMeasurement.station_code,
            func.count(StationMeasurement.id).label("records_count"),
            func.max(StationMeasurement.time).label("latest_time")
        )
        .group_by(StationMeasurement.station_code)
        .subquery()
    )

    stmt = (
        select(GroundStation, subq.c.records_count, subq.c.latest_time)
        .outerjoin(subq, GroundStation.station_code == subq.c.station_code)
    )

    if q:
        search_pattern = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                GroundStation.station_code.ilike(search_pattern),
                GroundStation.station_name.ilike(search_pattern),
                GroundStation.address.ilike(search_pattern)
            )
        )
    if status is not None:
        stmt = stmt.where(GroundStation.status == status)
    if has_data is not None:
        stmt = stmt.where(GroundStation.has_data == has_data)

    stmt = stmt.order_by(GroundStation.has_data.desc(), GroundStation.station_name.asc())

    result = await session.execute(stmt)
    rows = result.all()

    items: List[StationItem] = []
    for station, rec_count, latest_t in rows:
        items.append(
            StationItem(
                station_code=station.station_code,
                station_id=station.station_id,
                station_name=station.station_name,
                address=station.address,
                latitude=station.latitude,
                longitude=station.longitude,
                status=station.status,
                has_data=station.has_data,
                records_count=rec_count if rec_count else (0 if station.has_data else None),
                latest_time=latest_t.isoformat() if latest_t else None,
                created_at=station.created_at.isoformat() if station.created_at else None,
            )
        )
    return items


@router.get("/{station_code}", response_model=StationDetailResponse)
async def get_station_detail(
    station_code: str,
    session: AsyncSession = Depends(get_db_session)
) -> StationDetailResponse:
    """
    Retrieve station metadata, list of available measurement parameters, and date bounds.
    """
    stmt = select(GroundStation).where(GroundStation.station_code == station_code)
    res = await session.execute(stmt)
    station = res.scalar_one_or_none()
    if not station:
        raise HTTPException(
            status_code=404,
            detail=f"Ground station '{station_code}' not found."
        )

    available_parameters: List[str] = []
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    records_count: Optional[int] = 0 if station.has_data else None
    latest_time: Optional[str] = None

    if station.has_data:
        param_cols = list(PARAMETER_METADATA.keys())
        count_exprs = [func.count(getattr(StationMeasurement, p)).label(p) for p in param_cols]
        count_stmt = select(
            func.count(StationMeasurement.id).label("total"),
            func.min(StationMeasurement.time).label("min_t"),
            func.max(StationMeasurement.time).label("max_t"),
            *count_exprs
        ).where(StationMeasurement.station_code == station_code)

        c_res = await session.execute(count_stmt)
        c_row = c_res.one()

        records_count = c_row.total or 0
        if c_row.min_t:
            start_time = c_row.min_t.isoformat()
        if c_row.max_t:
            end_time = c_row.max_t.isoformat()
            latest_time = end_time

        for p in param_cols:
            if getattr(c_row, p, 0) > 0:
                available_parameters.append(p)

    return StationDetailResponse(
        station_code=station.station_code,
        station_id=station.station_id,
        station_name=station.station_name,
        address=station.address,
        latitude=station.latitude,
        longitude=station.longitude,
        status=station.status,
        has_data=station.has_data,
        records_count=records_count,
        latest_time=latest_time,
        created_at=station.created_at.isoformat() if station.created_at else None,
        available_parameters=available_parameters,
        start_time=start_time,
        end_time=end_time,
    )


@router.get("/{station_code}/measurements", response_model=MeasurementSeriesResponse)
async def get_station_measurements(
    station_code: str,
    parameter: str = Query("co", description="Parameter name (e.g. co, no2, pm2_5, temperature)"),
    from_date: Optional[str] = Query(None, description="Start date (ISO or YYYY-MM-DD)"),
    to_date: Optional[str] = Query(None, description="End date (ISO or YYYY-MM-DD)"),
    resolution: Optional[str] = Query(None, description="Resolution: 'hourly' or 'daily'"),
    session: AsyncSession = Depends(get_db_session)
) -> MeasurementSeriesResponse:
    """
    Query telemetry time-series and aggregate KPI metrics for a given station and parameter.
    Downsamples to daily average when requested or when date span exceeds 60 days.
    """
    # 1. Verify station existence
    stmt_st = select(GroundStation).where(GroundStation.station_code == station_code)
    res_st = await session.execute(stmt_st)
    station = res_st.scalar_one_or_none()
    if not station:
        raise HTTPException(
            status_code=404,
            detail=f"Ground station '{station_code}' not found."
        )

    # 2. Normalize parameter
    param_key = normalize_param_key(parameter)
    if not param_key or param_key not in PARAMETER_METADATA:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported parameter '{parameter}'. Supported parameters: {list(PARAMETER_METADATA.keys())}"
        )

    param_meta = PARAMETER_METADATA[param_key]
    param_info = ParameterInfo(
        key=param_key,
        name=param_meta["name"],
        unit=param_meta["unit"]
    )

    # If station has no data, return empty response immediately
    if not station.has_data:
        return MeasurementSeriesResponse(
            station_code=station_code,
            parameter=param_info,
            kpis=MeasurementKPIs(
                mean=0.0,
                min=0.0,
                max=0.0,
                stddev=0.0,
                latest=None,
                total_records=0,
                start_time=None,
                end_time=None
            ),
            timeseries=[]
        )

    # 3. Parse date range
    from_dt = parse_date_param(from_date)
    to_dt = parse_date_param(to_date, is_end_of_day=True)

    # 4. Determine downsampling
    is_daily = False
    if resolution:
        res_clean = resolution.strip().lower()
        if res_clean == "daily":
            is_daily = True
        elif res_clean == "hourly":
            is_daily = False
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid resolution '{resolution}'. Must be 'hourly' or 'daily'."
            )
    else:
        # Auto-downsample if explicit date span > 60 days
        if from_dt and to_dt:
            span_days = (to_dt - from_dt).total_seconds() / 86400.0
            if span_days > 60:
                is_daily = True

    col_attr = getattr(StationMeasurement, param_key)

    # 5. Compute KPIs across the selection
    stmt_stats = select(
        func.avg(col_attr),
        func.min(col_attr),
        func.max(col_attr),
        func.stddev(col_attr),
        func.count(StationMeasurement.id),
        func.min(StationMeasurement.time),
        func.max(StationMeasurement.time)
    ).where(StationMeasurement.station_code == station_code)

    if from_dt:
        stmt_stats = stmt_stats.where(StationMeasurement.time >= from_dt)
    if to_dt:
        stmt_stats = stmt_stats.where(StationMeasurement.time <= to_dt)

    res_stats = await session.execute(stmt_stats)
    avg_val, min_val, max_val, std_val, count_total, min_time, max_time = res_stats.one()

    # Query latest non-null value
    stmt_latest = select(col_attr).where(
        StationMeasurement.station_code == station_code,
        col_attr.is_not(None)
    )
    if from_dt:
        stmt_latest = stmt_latest.where(StationMeasurement.time >= from_dt)
    if to_dt:
        stmt_latest = stmt_latest.where(StationMeasurement.time <= to_dt)
    stmt_latest = stmt_latest.order_by(StationMeasurement.time.desc()).limit(1)

    res_latest = await session.execute(stmt_latest)
    latest_val = res_latest.scalar_one_or_none()

    kpis = MeasurementKPIs(
        mean=round(float(avg_val), 2) if avg_val is not None else 0.0,
        min=round(float(min_val), 2) if min_val is not None else 0.0,
        max=round(float(max_val), 2) if max_val is not None else 0.0,
        stddev=round(float(std_val), 2) if std_val is not None else 0.0,
        latest=round(float(latest_val), 2) if latest_val is not None else None,
        total_records=count_total or 0,
        start_time=min_time.isoformat() if min_time else None,
        end_time=max_time.isoformat() if max_time else None,
    )

    # 6. Fetch time-series
    if is_daily:
        bucket_expr = func.date_trunc("day", StationMeasurement.time).label("bucket")
        stmt_ts = select(
            bucket_expr,
            func.avg(col_attr).label("val")
        ).where(
            StationMeasurement.station_code == station_code
        )
        if from_dt:
            stmt_ts = stmt_ts.where(StationMeasurement.time >= from_dt)
        if to_dt:
            stmt_ts = stmt_ts.where(StationMeasurement.time <= to_dt)

        stmt_ts = stmt_ts.group_by(bucket_expr).order_by(bucket_expr.asc())
        res_ts = await session.execute(stmt_ts)
        timeseries: List[Tuple[str, Optional[float]]] = [
            (
                row.bucket.isoformat(),
                round(float(row.val), 2) if row.val is not None else None
            )
            for row in res_ts.all()
        ]
    else:
        stmt_ts = select(
            StationMeasurement.time,
            col_attr
        ).where(
            StationMeasurement.station_code == station_code
        )
        if from_dt:
            stmt_ts = stmt_ts.where(StationMeasurement.time >= from_dt)
        if to_dt:
            stmt_ts = stmt_ts.where(StationMeasurement.time <= to_dt)

        stmt_ts = stmt_ts.order_by(StationMeasurement.time.asc())
        res_ts = await session.execute(stmt_ts)
        timeseries = [
            (
                row[0].isoformat(),
                round(float(row[1]), 2) if row[1] is not None else None
            )
            for row in res_ts.all()
        ]

    return MeasurementSeriesResponse(
        station_code=station_code,
        parameter=param_info,
        kpis=kpis,
        timeseries=timeseries
    )


@router.get("/{station_code}/export")
async def export_station_csv(
    station_code: str,
    session: AsyncSession = Depends(get_db_session)
) -> StreamingResponse:
    """
    Stream a CSV export of all measurements recorded at the specified ground station.
    """
    stmt = select(GroundStation).where(GroundStation.station_code == station_code)
    res = await session.execute(stmt)
    station = res.scalar_one_or_none()
    if not station:
        raise HTTPException(
            status_code=404,
            detail=f"Ground station '{station_code}' not found."
        )

    columns = [
        "time", "co", "no", "no2", "nox", "o3", "so2", "pm1", "pm2_5", "pm10", "tsp",
        "temperature", "humidity", "pressure", "wind_speed", "wind_direction", "radiation", "rainfall"
    ]

    async def csv_stream():
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(columns)
        yield output.getvalue()
        output.seek(0)
        output.truncate(0)

        # Open dedicated async session for the streaming lifetime
        async with AsyncSessionLocal() as stream_session:
            stmt_meas = select(
                StationMeasurement.time,
                StationMeasurement.co,
                StationMeasurement.no,
                StationMeasurement.no2,
                StationMeasurement.nox,
                StationMeasurement.o3,
                StationMeasurement.so2,
                StationMeasurement.pm1,
                StationMeasurement.pm2_5,
                StationMeasurement.pm10,
                StationMeasurement.tsp,
                StationMeasurement.temperature,
                StationMeasurement.humidity,
                StationMeasurement.pressure,
                StationMeasurement.wind_speed,
                StationMeasurement.wind_direction,
                StationMeasurement.radiation,
                StationMeasurement.rainfall,
            ).where(
                StationMeasurement.station_code == station_code
            ).order_by(StationMeasurement.time.asc())

            result_stream = await stream_session.stream(stmt_meas)
            batch_count = 0
            async for row in result_stream:
                time_str = row[0].isoformat() if row[0] else ""
                row_vals = [time_str] + [str(v) if v is not None else "" for v in row[1:]]
                writer.writerow(row_vals)
                batch_count += 1
                if batch_count >= 100:
                    yield output.getvalue()
                    output.seek(0)
                    output.truncate(0)
                    batch_count = 0

            if output.getvalue():
                yield output.getvalue()
                output.seek(0)
                output.truncate(0)

    filename = f"station_{station_code}_measurements.csv"
    return StreamingResponse(
        csv_stream(),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )
