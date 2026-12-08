"""Xuất sounding ra tệp (U2.6): `GET /admin/export?format=csv|geojson`.

Dùng cùng bộ lọc với Explorer (`analytics.get_filters`). Kết quả đi theo luồng (không nạp cả bảng
vào bộ nhớ) và bị chặn ở `limit` dòng (mặc định và tối đa `API_EXPORT_MAX_ROWS`); nếu bộ lọc khớp
nhiều hơn thì phần đầu (theo thời gian) được trả và header `X-Truncated: true` báo đã cắt.
`X-Total-Rows` là số dòng khớp bộ lọc, `X-Exported-Rows` là số dòng thực sự gửi.

Số đo trạm xuất ở `GET /stations/{code}/export` (xem `co2.api.stations`).
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from co2.api.analytics import _SCAN, FiltersDep, LakeDep, _sources, _where

router = APIRouter(prefix="/admin", tags=["admin"])

COLUMNS = ["time", "latitude", "longitude", "xco2", "xco2_uncertainty", "sounding_id", "source"]

# Làm tròn ở mức dư so với độ chính xác của dữ liệu (float32): tránh 7.014166831970215 trong tệp xuất
_SELECT = """
    strftime(time, '%Y-%m-%dT%H:%M:%SZ') AS time,
    ROUND(ST_Y(geometry)::DOUBLE, 5) AS latitude, ROUND(ST_X(geometry)::DOUBLE, 5) AS longitude,
    ROUND(xco2::DOUBLE, 4) AS xco2, ROUND(xco2_uncertainty::DOUBLE, 4) AS xco2_uncertainty,
    sounding_id, source
"""


def _cell(value: object) -> str:
    return "" if value is None else str(value)


def _csv_chunks(batches: Iterator[list[tuple]]) -> Iterator[str]:
    yield ",".join(COLUMNS) + "\n"
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for rows in batches:
        for r in rows:
            writer.writerow([_cell(v) for v in r])
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)


def _geojson_chunks(batches: Iterator[list[tuple]]) -> Iterator[str]:
    yield '{"type":"FeatureCollection","features":['
    first = True
    for rows in batches:
        parts = []
        for time, lat, lon, xco2, unc, sid, source in rows:
            feature = {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {
                    "time": time,
                    "xco2": xco2,
                    "xco2_uncertainty": unc,
                    # UBIGINT vượt 2^53 thì JavaScript làm tròn số nguyên: để dạng chuỗi
                    "sounding_id": None if sid is None else str(sid),
                    "source": source,
                },
            }
            parts.append(json.dumps(feature, separators=(",", ":")))
        yield ("" if first else ",") + ",".join(parts)
        first = False
    yield "]}"


@router.get("/export", summary="Xuất sounding (CSV hoặc GeoJSON) theo bộ lọc")
def export_soundings(
    request: Request,
    lake: LakeDep,
    f: FiltersDep,
    fmt: Annotated[Literal["csv", "geojson"], Query(alias="format")] = "csv",
    limit: Annotated[int | None, Query(ge=1, description="Số dòng tối đa")] = None,
) -> StreamingResponse:
    max_rows = request.app.state.settings.export_max_rows
    if limit is None:
        limit = max_rows
    elif limit > max_rows:
        raise HTTPException(status_code=422, detail=f"limit tối đa là {max_rows}")

    srcs = _sources(lake, f)
    total = 0
    batches: Iterator[list[tuple]] = iter(())
    if srcs:
        where, params = _where(f)
        total = int(lake.query(f"SELECT count(*) FROM {_SCAN} {where}", [srcs, *params])[0][0])
        if total:
            batches = lake.stream(
                f"SELECT {_SELECT} FROM {_SCAN} {where} ORDER BY time, sounding_id LIMIT ?",
                [srcs, *params, limit],
            )
    exported = min(total, limit)
    chunks = _csv_chunks(batches) if fmt == "csv" else _geojson_chunks(batches)
    ext, media = ("csv", "text/csv") if fmt == "csv" else ("geojson", "application/geo+json")
    return StreamingResponse(
        chunks,
        media_type=f"{media}; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="soundings.{ext}"',
            "X-Total-Rows": str(total),
            "X-Exported-Rows": str(exported),
            "X-Truncated": "true" if total > limit else "false",
        },
    )
