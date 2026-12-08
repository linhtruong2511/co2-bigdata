"""Trạm quan trắc mặt đất (U4.1): danh mục (Postgres) + số đo (Parquet trên S3).

Mô hình lai của mục G: bảng `stations` ở Postgres (sửa được từ giao diện) và số đo dạng dọc
`processed/stations/measurements/station_id=<mã>/part-0.parquet`
(`time, station_id, parameter, value_raw, value, unit, qc_flag`). Endpoint ghép hai nguồn:

- `GET /stations`, `GET /stations/{code}`: danh mục + thống kê số đo (số dòng, khoảng thời gian);
- `GET /stations/{code}/measurements`: chuỗi thời gian một chỉ tiêu + KPI;
- `GET /stations/{code}/export`: CSV dạng ngang (mỗi chỉ tiêu một cột), truyền theo luồng;
- `POST /admin/stations`, `PATCH /admin/stations/{code}`: tạo/sửa trạm (chỉ danh mục).

Không có endpoint nhập số đo: tập CSV trạm là tập cố định, nhập một lần bằng
`python -m co2.stations` (xem `architecture.md`, mục "Dữ liệu trạm").

Quy ước:
- **`qc_flag`**: 0 tốt, 1 nghi ngờ, 2 loại. Mọi truy vấn số đo lấy `qc_flag <= max_qc` (mặc định 1:
  bỏ giá trị bị loại, giữ giá trị nghi ngờ).
- **Giờ**: số đo lưu UTC; ngày (`from_date`/`to_date` dạng `YYYY-MM-DD`, bậc `daily`) tính theo
  ngày **địa phương** `StationParams.tz` (Asia/Ho_Chi_Minh, không có DST). Thời điểm trả về là UTC (`Z`).
- Endpoint đọc danh mục là `async def` (Postgres); phần đọc Parquet (DuckDB, đồng bộ) chạy trong
  threadpool bằng `run_in_threadpool`.
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from co2 import domain
from co2.api.auth import SessionDep
from co2.api.deps import get_lake
from co2.api.lake import Lake
from co2.stations.params import DEFAULT_PARAMS, QC_RANGES
from co2.storage import paths
from co2.storage.models import Station

router = APIRouter(tags=["stations"])
admin_router = APIRouter(prefix="/admin", tags=["admin"])

LOCAL_TZ = ZoneInfo(DEFAULT_PARAMS.tz)
# Độ lệch UTC của giờ địa phương (giờ). Việt Nam không có DST nên là hằng số; dùng làm bước cộng
# trong SQL để chia ngày theo giờ địa phương.
LOCAL_OFFSET_HOURS = int(
    (LOCAL_TZ.utcoffset(datetime(2025, 1, 1)) or timedelta(0)).total_seconds() // 3600
)

# Khoảng thời gian dài hơn mức này (ngày) thì tự gộp theo ngày khi không chỉ định bậc
DAILY_AFTER_DAYS = 60
DEFAULT_MAX_QC = 1
CODE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

# Tên hiển thị của chỉ tiêu (khóa = `parameter` trong Parquet = `StationParams`). Đơn vị lấy từ
# QC_RANGES (cùng nguồn với bước chuẩn hóa), không lặp lại ở đây.
PARAMETER_NAMES: dict[str, str] = {
    "co": "Carbon monoxide (CO)",
    "no": "Nitơ monoxit (NO)",
    "no2": "Nitơ dioxit (NO2)",
    "nox": "Oxit nitơ (NOx)",
    "o3": "Ozone (O3)",
    "so2": "Lưu huỳnh dioxit (SO2)",
    "pm1": "Bụi siêu mịn PM1",
    "pm2_5": "Bụi mịn PM2.5",
    "pm10": "Bụi PM10",
    "tsp": "Tổng bụi lơ lửng (TSP)",
    "wind_speed": "Tốc độ gió",
    "wind_dir": "Hướng gió",
    "compass": "Hướng la bàn",
    "temperature": "Nhiệt độ không khí",
    "humidity": "Độ ẩm không khí",
    "pressure": "Áp suất khí quyển",
    "rainfall": "Lượng mưa",
    "rain_density": "Cường độ mưa",
    "radiation": "Bức xạ mặt trời",
}
# Tên cũ của giao diện legacy → khóa hiện hành
PARAMETER_ALIASES = {"wind_direction": "wind_dir"}
PARAMETER_KEYS: tuple[str, ...] = tuple(QC_RANGES)  # thứ tự cột của CSV xuất


def _unit(key: str) -> str:
    return QC_RANGES[key][0]


def normalize_parameter(raw: str) -> str:
    key = raw.strip().lower()
    key = PARAMETER_ALIASES.get(key, key)
    if key not in QC_RANGES:
        raise HTTPException(
            status_code=400,
            detail=f"Chỉ tiêu không hỗ trợ: {raw!r}. Hợp lệ: {', '.join(PARAMETER_KEYS)}",
        )
    return key


# ---------------------------------------------------------------- mô hình phản hồi
class StationOut(BaseModel):
    station_code: str
    name: str
    province: str | None
    station_type: str | None
    address: str | None
    latitude: float | None  # null khi coord_status != ok
    longitude: float | None
    coord_status: str  # ok | missing | out_of_bounds
    active: bool
    has_data: bool
    records_count: int | None  # số dòng số đo (mọi chỉ tiêu); null nếu trạm chưa có số đo
    start_time: str | None
    latest_time: str | None
    updated_at: datetime


class ParameterInfo(BaseModel):
    key: str
    name: str
    unit: str


class ParameterCoverage(ParameterInfo):
    n_records: int
    n_good: int  # qc_flag = 0
    start_time: str | None
    end_time: str | None


class StationDetail(StationOut):
    status_raw: str | None
    available_parameters: list[str]
    parameters: list[ParameterCoverage]


class MeasurementKPIs(BaseModel):
    mean: float
    min: float
    max: float
    stddev: float
    latest: float | None
    total_records: int
    start_time: str | None
    end_time: str | None


class MeasurementSeries(BaseModel):
    station_code: str
    parameter: ParameterInfo
    resolution: str  # hourly | daily (bậc thực tế đã dùng)
    max_qc: int
    kpis: MeasurementKPIs
    timeseries: list[tuple[str, float | None]]


# ---------------------------------------------------------------- tiện ích
def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(value: Any) -> float:
    """Làm tròn 2 chữ số; NULL/NaN → 0 (như legacy)."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return 0.0
    return round(float(value), 2)


def parse_bound(value: str | None, *, end: bool = False) -> datetime | None:
    """`YYYY-MM-DD` → đầu (hoặc cuối, nếu `end`) ngày **địa phương**; ISO có múi giờ → giữ nguyên;
    ISO không múi giờ → coi là giờ địa phương. Kết quả là thời điểm UTC."""
    if value is None or not value.strip():
        return None
    text = value.strip()
    try:
        if len(text) <= 10:
            d = date.fromisoformat(text)
            local = datetime.combine(d, time.max if end else time.min)
        else:
            local = datetime.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Thời điểm không hợp lệ {text!r}: dùng YYYY-MM-DD hoặc ISO 8601",
        ) from exc
    if local.tzinfo is None:
        local = local.replace(tzinfo=LOCAL_TZ)
    return local.astimezone(UTC)


def _scan_one(lake: Lake, code: str) -> str:
    return lake.prefix + paths.station_measurements_of(code)


def _scan_all_pattern(lake: Lake) -> str:
    return f"{lake.prefix}{paths.PROCESSED}/stations/measurements/station_id=*/part-0.parquet"


_READ = "read_parquet(?, hive_partitioning = false)"


def _stats_by_station(lake: Lake) -> dict[str, tuple[int, datetime, datetime]]:
    """Số dòng và khoảng thời gian số đo của mọi trạm có Parquet. Rỗng nếu chưa có tệp nào
    (không gọi `read_parquet` với mẫu không khớp: DuckDB báo lỗi)."""
    files = [r[0] for r in lake.query("SELECT file FROM glob(?)", [_scan_all_pattern(lake)])]
    if not files:
        return {}
    rows = lake.query(
        f"SELECT station_id, count(*), min(time), max(time) FROM {_READ} GROUP BY 1", [files]
    )
    return {str(c): (int(n), t0, t1) for c, n, t0, t1 in rows}


def _station_out(row: Station, stats: dict[str, tuple[int, datetime, datetime]]) -> dict[str, Any]:
    st = stats.get(row.station_code)
    return {
        "station_code": row.station_code,
        "name": row.name,
        "province": row.province,
        "station_type": row.station_type,
        "address": row.address,
        "latitude": row.latitude,
        "longitude": row.longitude,
        "coord_status": row.coord_status,
        "active": row.active,
        "has_data": bool(row.has_measurements),
        "records_count": st[0] if st else (0 if row.has_measurements else None),
        "start_time": _iso(st[1]) if st else None,
        "latest_time": _iso(st[2]) if st else None,
        "updated_at": row.updated_at,
    }


async def _get_station(session: SessionDep, code: str) -> Station:
    row = await session.get(Station, code)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Không có trạm {code!r}")
    return row


LakeDep = Annotated[Lake, Depends(get_lake)]


# ---------------------------------------------------------------- danh sách và chi tiết
@router.get("/stations", response_model=list[StationOut], summary="Danh sách trạm")
async def list_stations(
    session: SessionDep,
    lake: LakeDep,
    q: Annotated[
        str | None, Query(max_length=100, description="Tìm theo mã, tên, tỉnh, địa chỉ")
    ] = None,
    active: Annotated[bool | None, Query(description="Lọc theo trạng thái hoạt động")] = None,
    has_data: Annotated[bool | None, Query(description="Chỉ trạm có (hoặc chưa có) số đo")] = None,
) -> list[dict[str, Any]]:
    stmt = select(Station)
    if q and q.strip():
        term = q.strip().replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
        like = f"%{term}%"
        stmt = stmt.where(
            or_(
                Station.station_code.ilike(like, escape="\\"),
                Station.name.ilike(like, escape="\\"),
                Station.province.ilike(like, escape="\\"),
                Station.address.ilike(like, escape="\\"),
            )
        )
    if active is not None:
        stmt = stmt.where(Station.active == active)
    if has_data is not None:
        stmt = stmt.where(Station.has_measurements == has_data)
    stmt = stmt.order_by(Station.has_measurements.desc(), Station.name, Station.station_code)
    rows = (await session.execute(stmt)).scalars().all()
    stats = await run_in_threadpool(_stats_by_station, lake)
    return [_station_out(r, stats) for r in rows]


def _coverage(lake: Lake, code: str) -> list[ParameterCoverage]:
    rows = lake.query(
        f"""
        SELECT parameter, count(*), count(*) FILTER (WHERE qc_flag = 0), min(time), max(time)
        FROM {_READ} GROUP BY parameter
        """,
        [_scan_one(lake, code)],
    )
    out = []
    for key, n, n_good, t0, t1 in rows:
        if key not in QC_RANGES:  # chỉ tiêu lạ trong Parquet: bỏ qua thay vì làm hỏng cả trang
            continue
        out.append(
            ParameterCoverage(
                key=key,
                name=PARAMETER_NAMES.get(key, key),
                unit=_unit(key),
                n_records=int(n),
                n_good=int(n_good),
                start_time=_iso(t0),
                end_time=_iso(t1),
            )
        )
    out.sort(key=lambda p: PARAMETER_KEYS.index(p.key))
    return out


@router.get("/stations/{station_code}", response_model=StationDetail, summary="Chi tiết một trạm")
async def get_station(station_code: str, session: SessionDep, lake: LakeDep) -> dict[str, Any]:
    row = await _get_station(session, station_code)
    stats = await run_in_threadpool(_stats_by_station, lake)
    params = (
        await run_in_threadpool(_coverage, lake, station_code) if row.station_code in stats else []
    )
    return {
        **_station_out(row, stats),
        "status_raw": row.status_raw,
        "available_parameters": [p.key for p in params],
        "parameters": params,
    }


# ---------------------------------------------------------------- chuỗi thời gian
def _series(
    lake: Lake,
    code: str,
    key: str,
    t0: datetime | None,
    t1: datetime | None,
    resolution: str | None,
    max_qc: int,
) -> tuple[MeasurementKPIs, str, list[tuple[str, float | None]]]:
    where = "WHERE parameter = ? AND qc_flag <= ?"
    params: list[Any] = [key, max_qc]
    if t0 is not None:
        where += " AND time >= ?"
        params.append(t0)
    if t1 is not None:
        where += " AND time <= ?"
        params.append(t1)
    src = _scan_one(lake, code)

    n, mean, vmin, vmax, std, first, last = lake.query(
        f"""
        SELECT count(*), avg(value::DOUBLE), min(value::DOUBLE), max(value::DOUBLE),
               stddev_samp(value::DOUBLE), min(time), max(time)
        FROM {_READ} {where}
        """,
        [src, *params],
    )[0]
    latest = None
    if n:
        latest = lake.query(
            f"SELECT value::DOUBLE FROM {_READ} {where} ORDER BY time DESC LIMIT 1", [src, *params]
        )[0][0]
    kpis = MeasurementKPIs(
        mean=_num(mean),
        min=_num(vmin),
        max=_num(vmax),
        stddev=_num(std),
        latest=None if latest is None else _num(latest),
        total_records=int(n),
        start_time=_iso(first),
        end_time=_iso(last),
    )
    if not n:
        return kpis, resolution or "hourly", []

    if resolution is None:
        span_days = (last - first).total_seconds() / 86400.0
        resolution = "daily" if span_days > DAILY_AFTER_DAYS else "hourly"
    if resolution == "daily":
        shift = f"INTERVAL {LOCAL_OFFSET_HOURS} HOUR"
        rows = lake.query(
            f"""
            SELECT date_trunc('day', time + {shift}) - {shift} AS bucket, avg(value::DOUBLE)
            FROM {_READ} {where} GROUP BY bucket ORDER BY bucket
            """,
            [src, *params],
        )
    else:
        rows = lake.query(
            f"SELECT time, value::DOUBLE FROM {_READ} {where} ORDER BY time", [src, *params]
        )
    series = [(_iso(t) or "", None if v is None else round(float(v), 2)) for t, v in rows]
    return kpis, resolution, series


@router.get(
    "/stations/{station_code}/measurements",
    response_model=MeasurementSeries,
    summary="Chuỗi thời gian một chỉ tiêu của trạm",
)
async def get_measurements(
    station_code: str,
    session: SessionDep,
    lake: LakeDep,
    parameter: Annotated[str, Query(description="Khóa chỉ tiêu, vd co, pm2_5, temperature")] = "co",
    from_date: Annotated[
        str | None, Query(description="YYYY-MM-DD (giờ địa phương) hoặc ISO 8601")
    ] = None,
    to_date: Annotated[
        str | None, Query(description="như from_date; ngày trống = hết ngày đó")
    ] = None,
    resolution: Annotated[str | None, Query(pattern="^(hourly|daily)$")] = None,
    max_qc: Annotated[
        int, Query(ge=0, le=2, description="Lấy qc_flag <= giá trị này")
    ] = DEFAULT_MAX_QC,
) -> MeasurementSeries:
    row = await _get_station(session, station_code)
    key = normalize_parameter(parameter)
    t0, t1 = parse_bound(from_date), parse_bound(to_date, end=True)
    if t0 and t1 and t0 > t1:
        raise HTTPException(status_code=422, detail="from_date phải trước hoặc bằng to_date")
    info = ParameterInfo(key=key, name=PARAMETER_NAMES.get(key, key), unit=_unit(key))
    if not row.has_measurements:
        return MeasurementSeries(
            station_code=row.station_code,
            parameter=info,
            resolution=resolution or "hourly",
            max_qc=max_qc,
            kpis=MeasurementKPIs(
                mean=0,
                min=0,
                max=0,
                stddev=0,
                latest=None,
                total_records=0,
                start_time=None,
                end_time=None,
            ),
            timeseries=[],
        )
    kpis, used, series = await run_in_threadpool(
        _series, lake, row.station_code, key, t0, t1, resolution, max_qc
    )
    return MeasurementSeries(
        station_code=row.station_code,
        parameter=info,
        resolution=used,
        max_qc=max_qc,
        kpis=kpis,
        timeseries=series,
    )


# ---------------------------------------------------------------- xuất CSV
def _csv_chunks(batches: Iterator[list[tuple]]) -> Iterator[str]:
    yield ",".join(["time", *PARAMETER_KEYS]) + "\n"
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for rows in batches:
        for t, *vals in rows:
            w.writerow([_iso(t), *("" if v is None else repr(round(float(v), 4)) for v in vals)])
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)


@router.get("/stations/{station_code}/export", summary="Xuất số đo của trạm (CSV)")
async def export_station(
    station_code: str,
    session: SessionDep,
    lake: LakeDep,
    max_qc: Annotated[int, Query(ge=0, le=2)] = DEFAULT_MAX_QC,
) -> StreamingResponse:
    row = await _get_station(session, station_code)
    if not row.has_measurements:
        raise HTTPException(status_code=404, detail=f"Trạm {station_code!r} chưa có số đo")
    # Khóa chỉ tiêu lấy từ hằng số QC_RANGES (không phải đầu vào người dùng) nên ghép vào SQL an toàn
    cols = ", ".join(
        f"max(value::DOUBLE) FILTER (WHERE parameter = '{k}') AS {k}" for k in PARAMETER_KEYS
    )
    batches = await run_in_threadpool(
        lake.stream,
        f"SELECT time, {cols} FROM {_READ} WHERE qc_flag <= ? GROUP BY time ORDER BY time",
        [_scan_one(lake, row.station_code), max_qc],
    )
    # Tên tệp chỉ gồm ký tự an toàn (mã trạm đã có trong CSDL, lọc thêm cho chắc)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", row.station_code)
    return StreamingResponse(
        _csv_chunks(batches),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="station_{safe}_measurements.csv"'},
    )


# ---------------------------------------------------------------- tạo / sửa danh mục (admin)
def _check_in_aoi(lat: float, lon: float) -> None:
    west, south, east, north = domain.AOI
    if not (south <= lat <= north and west <= lon <= east):
        raise HTTPException(
            status_code=422,
            detail=f"Tọa độ ngoài vùng nghiên cứu (kinh độ {west}–{east}, vĩ độ {south}–{north})",
        )


def _point(lat: float, lon: float) -> Any:
    from geoalchemy2.shape import from_shape
    from shapely.geometry import Point

    return from_shape(Point(lon, lat), srid=4326)


class StationCreate(BaseModel):
    model_config = {"extra": "forbid"}

    station_code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)
    province: str | None = Field(default=None, max_length=100)
    station_type: str | None = Field(default=None, max_length=100)
    address: str | None = Field(default=None, max_length=500)
    active: bool = True


class StationUpdate(BaseModel):
    """Chỉ trường có gửi mới đổi. `latitude` và `longitude` phải đi cùng nhau."""

    model_config = {"extra": "forbid"}

    name: str | None = Field(default=None, min_length=1, max_length=200)
    latitude: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    province: str | None = Field(default=None, max_length=100)
    station_type: str | None = Field(default=None, max_length=100)
    address: str | None = Field(default=None, max_length=500)
    active: bool | None = None


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


@admin_router.post(
    "/stations", response_model=StationOut, status_code=201, summary="Tạo trạm trong danh mục"
)
async def create_station(body: StationCreate, session: SessionDep) -> dict[str, Any]:
    code = body.station_code.strip()
    if not CODE_RE.fullmatch(code):
        raise HTTPException(
            status_code=422, detail="Mã trạm chỉ gồm chữ, số, '_', '-', '.' (tối đa 64 ký tự)"
        )
    name = _clean(body.name)
    if name is None:
        raise HTTPException(status_code=422, detail="Tên trạm không được trống")
    _check_in_aoi(body.latitude, body.longitude)
    row = Station(
        station_code=code,
        name=name,
        province=_clean(body.province),
        station_type=_clean(body.station_type),
        address=_clean(body.address),
        latitude=body.latitude,
        longitude=body.longitude,
        geom=_point(body.latitude, body.longitude),
        coord_status="ok",
        active=body.active,
        has_measurements=False,
    )
    session.add(row)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=f"Trạm {code!r} đã tồn tại") from exc
    await session.refresh(row)
    return _station_out(row, {})


@admin_router.patch(
    "/stations/{station_code}", response_model=StationOut, summary="Sửa thông tin trạm"
)
async def update_station(
    station_code: str, body: StationUpdate, session: SessionDep, lake: LakeDep
) -> dict[str, Any]:
    fields = body.model_fields_set
    if not fields:
        raise HTTPException(status_code=422, detail="Không có trường nào để cập nhật")
    if (body.latitude is None) != (body.longitude is None):
        raise HTTPException(status_code=422, detail="Vĩ độ và kinh độ phải đi cùng nhau")
    for field in ("name", "active"):
        if field in fields and getattr(body, field) is None:
            raise HTTPException(status_code=422, detail=f"{field} không được null")
    row = await _get_station(session, station_code)
    if "name" in fields:
        name = _clean(body.name)
        if name is None:
            raise HTTPException(status_code=422, detail="Tên trạm không được trống")
        row.name = name
    for field in ("province", "station_type", "address"):
        if field in fields:
            setattr(row, field, _clean(getattr(body, field)))
    if "active" in fields:
        row.active = bool(body.active)
    if body.latitude is not None and body.longitude is not None:
        _check_in_aoi(body.latitude, body.longitude)
        row.latitude, row.longitude = body.latitude, body.longitude
        row.geom = _point(body.latitude, body.longitude)
        row.coord_status = "ok"
    row.updated_at = func.now()
    await session.commit()
    await session.refresh(row)
    stats = await run_in_threadpool(_stats_by_station, lake)
    return _station_out(row, stats)
