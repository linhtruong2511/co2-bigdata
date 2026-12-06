"""Ghi danh mục trạm vào bảng `stations` theo kiểu idempotent (`INSERT ... ON CONFLICT`).

- `upsert_stations`: chèn mới hoặc cập nhật các cột lấy từ tệp danh mục; **giữ nguyên**
  `has_measurements` (do bước `process` đặt, không phải do tệp danh mục).
- `mark_has_measurements`: chỉ đặt `true`, không bao giờ đặt `false` (đơn điệu, chạy lại an toàn).
"""

from __future__ import annotations

from collections.abc import Iterable

import pandas as pd
from geoalchemy2.shape import from_shape
from shapely.geometry import Point
from sqlalchemy import Engine, func, update
from sqlalchemy.dialects.postgresql import insert

from co2.storage.db import get_engine
from co2.storage.models import Station

_FROM_CSV = (
    "name",
    "province",
    "station_type",
    "address",
    "latitude",
    "longitude",
    "geom",
    "coord_status",
    "active",
    "status_raw",
)


def _records(df: pd.DataFrame) -> list[dict]:
    """DataFrame → danh sách dict thuần Python; NaN/NA → None (NULL), dựng `geom` từ lat/lon."""
    clean = df.astype(object).where(df.notna(), None)
    out = []
    for r in clean.to_dict("records"):
        lat, lon = r.get("latitude"), r.get("longitude")
        r["geom"] = None if lat is None or lon is None else from_shape(Point(lon, lat), srid=4326)
        r["active"] = bool(r["active"])
        out.append(r)
    return out


def upsert_stations(df: pd.DataFrame, *, engine: Engine | None = None) -> int:
    """Ghi các dòng danh mục (cột như ``co2.stations.catalog_file.CATALOG_COLUMNS``).

    Trùng `station_code` thì cập nhật mọi cột lấy từ tệp danh mục và `updated_at`; giữ
    `has_measurements`. Trả về số dòng nhận vào.
    """
    records = _records(df)
    if not records:
        return 0
    stmt = insert(Station)
    stmt = stmt.on_conflict_do_update(
        index_elements=["station_code"],
        set_={**{c: stmt.excluded[c] for c in _FROM_CSV}, "updated_at": func.now()},
    )
    with (engine or get_engine()).begin() as conn:
        conn.execute(stmt, records)
    return len(records)


def mark_has_measurements(codes: Iterable[str], *, engine: Engine | None = None) -> set[str]:
    """Đặt `has_measurements = true` cho các mã có trong bảng; trả về tập mã **không** có."""
    wanted = set(codes)
    if not wanted:
        return set()
    stmt = (
        update(Station)
        .where(Station.station_code.in_(wanted))
        .values(has_measurements=True)
        .returning(Station.station_code)
    )
    with (engine or get_engine()).begin() as conn:
        found = set(conn.execute(stmt).scalars())
    return wanted - found
