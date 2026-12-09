"""Endpoint phân tích sounding cho Explorer (U1.13–U1.18): `metadata`, `stats`, `timeseries`,
`histogram`, `points`.

Hình dạng JSON giữ như `legacy/co2_app` để giao diện cũ gần như không phải sửa, trừ điều chỉnh có chủ ý:
- tên vệ tinh trả về dạng ``OCO2`` (chữ hoa) nhưng lưu/đọc theo ``source=oco2`` của pipeline;
- không có bộ lọc ``quality_flag`` (pipeline chỉ giữ flag 0; tham số cũ nếu FE còn gửi thì bị bỏ qua);
- ``metadata.default_selection`` là tháng mới nhất có dữ liệu (``null`` nếu kho rỗng);
- ``points`` trả thêm ``total``/``sampled`` và lấy mẫu đều khi vượt ``limit``.

Endpoint là ``def`` (không ``async``): DuckDB là thư viện đồng bộ nên FastAPI chạy chúng trong
threadpool thay vì chặn event loop.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from co2.api import boundaries
from co2.api.deps import get_lake
from co2.api.lake import (
    BBox,
    FilterError,
    Lake,
    build_filters,
    parse_bbox,
    parse_month,
    validate_bbox,
)

router = APIRouter(tags=["analytics"])

_SOURCE_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,31}")
# Đọc mọi tệp đã chọn; union_by_name để tệp thiếu cột (vd sounding_id) cho NULL thay vì lỗi.
# hive_partitioning tắt: khóa `source=` của đường dẫn trùng cột `source` trong tệp.
_SCAN = "read_parquet(?, hive_partitioning = false, union_by_name = true)"
_MAX_HISTOGRAM_BINS = 2_000
POINT_COLUMNS = ["latitude", "longitude", "xco2", "sounding_id", "time", "satellite"]


# ---------------------------------------------------------------- bộ lọc dùng chung (U1.13)
@dataclass(frozen=True)
class Filters:
    satellites: tuple[str, ...] = ()  # tên nguồn chữ thường; rỗng = mọi nguồn
    year: int | None = None
    month: str | None = None  # "09", "Q3", "all"... như `lake.parse_month`; None = cả năm
    bbox: BBox | None = None
    min_xco2: float | None = None
    max_xco2: float | None = None
    province: str | None = None  # mã tỉnh (`boundaries`); lọc chính xác theo đa giác


def make_filters(
    *,
    satellites: list[str] | None = None,
    year: int | None = None,
    month: str | None = None,
    bbox: str | None = None,
    min_lat: float | None = None,
    max_lat: float | None = None,
    min_lon: float | None = None,
    max_lon: float | None = None,
    min_xco2: float | None = None,
    max_xco2: float | None = None,
    province: str | None = None,
) -> Filters:
    """Gom, chuẩn hóa và kiểm tra tham số lọc; sai → :class:`FilterError`."""
    names: list[str] = []
    for item in satellites or []:
        for part in str(item).split(","):
            name = part.strip().lower()
            if not name:
                continue
            if not _SOURCE_RE.fullmatch(name):
                raise FilterError(f"tên vệ tinh không hợp lệ: {part.strip()!r}")
            if name not in names:
                names.append(name)

    parse_month(month)  # kiểm tra sớm; Filters giữ nguyên chuỗi gốc

    corners = (min_lat, max_lat, min_lon, max_lon)
    box: BBox | None = None
    if bbox is not None and any(v is not None for v in corners):
        raise FilterError("dùng bbox hoặc min/max_lat/lon, không dùng cả hai")
    if bbox is not None:
        box = validate_bbox(parse_bbox(bbox))
    elif any(v is not None for v in corners):
        # Góc nào thiếu thì mở hết trục đó (legacy bỏ qua cả cặp nếu thiếu một đầu)
        box = validate_bbox(
            (
                -180.0 if min_lon is None else min_lon,
                -90.0 if min_lat is None else min_lat,
                180.0 if max_lon is None else max_lon,
                90.0 if max_lat is None else max_lat,
            )
        )

    code: str | None = None
    if province is not None and province.strip():
        code = province.strip()
        if boundaries.get_province(code) is None:
            raise FilterError(f"mã tỉnh không hợp lệ: {code!r}")

    build_filters(box, min_xco2, max_xco2)  # chỉ để kiểm tra khoảng XCO2
    return Filters(tuple(names), year, month, box, min_xco2, max_xco2, code)


def get_filters(
    satellites: Annotated[
        list[str] | None,
        Query(
            description="Nguồn, vd OCO2; lặp tham số hoặc ngăn bằng dấu phẩy. Bỏ trống = mọi nguồn"
        ),
    ] = None,
    satellite: Annotated[list[str] | None, Query(description="Bí danh của `satellites`")] = None,
    year: Annotated[int | None, Query(ge=1900, le=2200, description="Năm")] = None,
    month: Annotated[str | None, Query(description="01..12, Q1..Q4 hoặc all")] = None,
    bbox: Annotated[str | None, Query(description="min_lon,min_lat,max_lon,max_lat")] = None,
    min_lat: Annotated[float | None, Query(description="Vĩ độ cận dưới")] = None,
    max_lat: Annotated[float | None, Query(description="Vĩ độ cận trên")] = None,
    min_lon: Annotated[float | None, Query(description="Kinh độ cận dưới")] = None,
    max_lon: Annotated[float | None, Query(description="Kinh độ cận trên")] = None,
    min_xco2: Annotated[float | None, Query(description="XCO2 cận dưới (ppm)")] = None,
    max_xco2: Annotated[float | None, Query(description="XCO2 cận trên (ppm)")] = None,
    province: Annotated[
        str | None,
        Query(
            description="Mã tỉnh/thành (`GET /boundaries/provinces`, vd 225 = Quảng Ninh); lọc theo đa giác"
        ),
    ] = None,
) -> Filters:
    try:
        return make_filters(
            satellites=[*(satellites or []), *(satellite or [])],
            year=year,
            month=month,
            bbox=bbox,
            min_lat=min_lat,
            max_lat=max_lat,
            min_lon=min_lon,
            max_lon=max_lon,
            min_xco2=min_xco2,
            max_xco2=max_xco2,
            province=province,
        )
    except FilterError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


FiltersDep = Annotated[Filters, Depends(get_filters)]
LakeDep = Annotated[Lake, Depends(get_lake)]


def _where(f: Filters) -> tuple[str, list[float | str]]:
    bbox, wkt = f.bbox, None
    if f.province is not None:
        region = boundaries.provinces()[f.province]
        wkt = region.wkt
        # bbox của tỉnh để loại sớm trước khi kiểm đa giác (bbox người dùng, nếu có, vẫn là điều kiện thêm)
        if bbox is None:
            bbox = region.bbox
    return build_filters(bbox, f.min_xco2, f.max_xco2, wkt)


def _sources(lake: Lake, f: Filters) -> list[str]:
    return lake.resolve(f.satellites, f.year, f.month)


def _and(where: str, condition: str) -> str:
    return f"{where} AND {condition}" if where else f"WHERE {condition}"


def _num(value: Any) -> float:
    """Số thực làm tròn 2 chữ số; NULL/NaN → 0 (như legacy)."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return 0.0
    return round(float(value), 2)


# ---------------------------------------------------------------- metadata (U1.14)
class TimelineItem(BaseModel):
    satellite: str
    year: int
    months: list[str]


class DefaultSelection(BaseModel):
    satellite: str
    year: int
    month: str


class MetadataResponse(BaseModel):
    satellites: list[str]
    available_years: list[int]
    timeline: list[TimelineItem]
    default_selection: DefaultSelection | None


@router.get("/metadata", response_model=MetadataResponse, summary="Nguồn, năm, tháng có dữ liệu")
def get_metadata(lake: LakeDep) -> MetadataResponse:
    cat = lake.catalog()
    latest = cat.latest()
    return MetadataResponse(
        satellites=[s.upper() for s in cat.sources()],
        available_years=cat.years(),
        timeline=[
            TimelineItem(satellite=s.upper(), year=y, months=[f"{m:02d}" for m in ms])
            for s, y, ms in cat.timeline()
        ],
        default_selection=None
        if latest is None
        else DefaultSelection(
            satellite=latest[0].upper(), year=latest[1], month=f"{latest[2]:02d}"
        ),
    )


# ---------------------------------------------------------------- stats (U1.15)
class Co2Stats(BaseModel):
    total_soundings: int
    mean_xco2: float
    stddev_xco2: float
    min_xco2: float
    max_xco2: float
    median_xco2: float


@router.get("/stats", response_model=Co2Stats, summary="Thống kê tổng hợp XCO2")
def get_stats(lake: LakeDep, f: FiltersDep) -> Co2Stats:
    srcs = _sources(lake, f)
    if not srcs:
        return Co2Stats(
            total_soundings=0, mean_xco2=0, stddev_xco2=0, min_xco2=0, max_xco2=0, median_xco2=0
        )
    where, params = _where(f)
    # Ép DOUBLE: trung vị/trung bình trên cột FLOAT lệch ~1e-5 (kết quả spike U1.7)
    rows = lake.query(
        f"""
        SELECT count(*), avg(xco2::DOUBLE), stddev_samp(xco2::DOUBLE),
               min(xco2::DOUBLE), max(xco2::DOUBLE), median(xco2::DOUBLE)
        FROM {_SCAN} {where}
        """,
        [srcs, *params],
    )
    n, mean, std, lo, hi, med = rows[0]
    if not n:
        return Co2Stats(
            total_soundings=0, mean_xco2=0, stddev_xco2=0, min_xco2=0, max_xco2=0, median_xco2=0
        )
    return Co2Stats(
        total_soundings=int(n),
        mean_xco2=_num(mean),
        stddev_xco2=_num(std),
        min_xco2=_num(lo),
        max_xco2=_num(hi),
        median_xco2=_num(med),
    )


# ---------------------------------------------------------------- timeseries (U1.16)
class TimeSeriesPoint(BaseModel):
    satellite: str
    year: int
    month: str
    mean_xco2: float
    count: int


@router.get(
    "/timeseries", response_model=list[TimeSeriesPoint], summary="XCO2 trung bình theo tháng"
)
def get_timeseries(lake: LakeDep, f: FiltersDep) -> list[TimeSeriesPoint]:
    srcs = _sources(lake, f)
    if not srcs:
        return []
    where, params = _where(f)
    # Tháng tính theo `file_day` (ngày của tệp, cũng là phân vùng), không theo `time`: tệp ngày D
    # có thể chứa sounding 23:59:59 của D-1
    rows = lake.query(
        f"""
        SELECT upper(source), CAST(substr(file_day, 1, 4) AS INTEGER) AS y,
               substr(file_day, 6, 2) AS m, avg(xco2::DOUBLE), count(*)
        FROM {_SCAN} {where}
        GROUP BY 1, 2, 3
        ORDER BY y, m, 1
        """,
        [srcs, *params],
    )
    return [
        TimeSeriesPoint(
            satellite=r[0], year=r[1], month=r[2], mean_xco2=_num(r[3]), count=int(r[4])
        )
        for r in rows
    ]


# ---------------------------------------------------------------- histogram (U1.17)
class HistogramBin(BaseModel):
    bin_start: float
    bin_end: float
    count: int


@router.get("/histogram", response_model=list[HistogramBin], summary="Phân bố tần suất XCO2")
def get_histogram(
    lake: LakeDep,
    f: FiltersDep,
    min_ppm: Annotated[float, Query(description="Cận dưới dải phân tích (ppm)")] = 395.0,
    max_ppm: Annotated[float, Query(description="Cận trên dải phân tích (ppm)")] = 435.0,
    bin_step: Annotated[float, Query(gt=0, description="Bước mỗi bin (ppm)")] = 2.0,
) -> list[HistogramBin]:
    if not (math.isfinite(min_ppm) and math.isfinite(max_ppm) and math.isfinite(bin_step)):
        raise HTTPException(status_code=422, detail="min_ppm, max_ppm, bin_step phải là số hữu hạn")
    if min_ppm >= max_ppm:
        raise HTTPException(status_code=400, detail="min_ppm must be less than max_ppm")
    n_bins = math.ceil((max_ppm - min_ppm) / bin_step - 1e-9)
    if n_bins > _MAX_HISTOGRAM_BINS:
        raise HTTPException(
            status_code=422,
            detail=f"quá nhiều bin ({n_bins} > {_MAX_HISTOGRAM_BINS}): tăng bin_step",
        )

    counts: dict[int, int] = {}
    srcs = _sources(lake, f)
    if srcs:
        where, params = _where(f)
        where = _and(where, "xco2 >= ? AND xco2 < ?")
        rows = lake.query(
            f"""
            SELECT CAST(floor((xco2::DOUBLE - ?) / ?) AS BIGINT) AS idx, count(*)
            FROM {_SCAN} {where}
            GROUP BY idx
            """,
            [min_ppm, bin_step, srcs, *params, min_ppm, max_ppm],
        )
        counts = {int(i): int(c) for i, c in rows}

    return [
        HistogramBin(
            bin_start=round(min_ppm + i * bin_step, 6),
            bin_end=round(min_ppm + (i + 1) * bin_step, 6),
            count=counts.get(i, 0),
        )
        for i in range(n_bins)
    ]


# ---------------------------------------------------------------- points (U1.18)
class PointsResponse(BaseModel):
    count: int  # số điểm trong `data`
    columns: list[str]
    data: list[list[Any]]
    total: int  # số điểm khớp bộ lọc (trước khi lấy mẫu/phân trang)
    sampled: bool  # true: vượt `limit` nên `data` là mẫu đều, không phải toàn bộ


@router.get("/points", response_model=PointsResponse, summary="Các sounding để vẽ bản đồ")
def get_points(
    request: Request,
    lake: LakeDep,
    f: FiltersDep,
    limit: Annotated[int, Query(ge=1, description="Số điểm tối đa trả về")] = 25_000,
    offset: Annotated[int, Query(ge=0, description="Bỏ qua N điểm đầu (sau khi lấy mẫu)")] = 0,
) -> PointsResponse:
    max_limit = request.app.state.settings.max_limit
    if limit > max_limit:
        raise HTTPException(status_code=422, detail=f"limit tối đa là {max_limit}")

    srcs = _sources(lake, f)
    if not srcs:
        return PointsResponse(count=0, columns=POINT_COLUMNS, data=[], total=0, sampled=False)
    where, params = _where(f)

    total = int(lake.query(f"SELECT count(*) FROM {_SCAN} {where}", [srcs, *params])[0][0])
    if total == 0:
        return PointsResponse(count=0, columns=POINT_COLUMNS, data=[], total=0, sampled=False)

    select = """
        ROUND(ST_Y(geometry), 5) AS latitude, ROUND(ST_X(geometry), 5) AS longitude,
        ROUND(xco2::DOUBLE, 2) AS xco2_ppm, sounding_id,
        strftime(time, '%Y-%m-%d %H:%M:%S') AS time_utc, upper(source) AS satellite
    """
    # Vượt limit: lấy mỗi `step` điểm theo thứ tự thời gian, để mẫu phủ đều cả khoảng thời gian
    # (lấy N điểm đầu chỉ phủ vài ngày đầu tháng)
    step = max(1, math.ceil(total / limit))
    if step == 1:
        rows = lake.query(
            f"SELECT {select} FROM {_SCAN} {where} ORDER BY time, sounding_id LIMIT ? OFFSET ?",
            [srcs, *params, limit, offset],
        )
    else:
        rows = lake.query(
            f"""
            SELECT * EXCLUDE (rn) FROM (
                SELECT {select},
                       row_number() OVER (ORDER BY time, sounding_id) - 1 AS rn
                FROM {_SCAN} {where}
            ) WHERE rn % ? = 0
            ORDER BY rn LIMIT ? OFFSET ?
            """,
            [srcs, *params, step, limit, offset],
        )
    data = [list(r) for r in rows]
    return PointsResponse(
        count=len(data), columns=POINT_COLUMNS, data=data, total=total, sampled=step > 1
    )
