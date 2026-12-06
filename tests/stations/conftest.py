"""Fixture cho test gói co2.stations: tạo CSV trạm nhỏ giống dữ liệu thật."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

META_COLUMNS = ["stationId", "stationCode", "stationName", "getTime"]
CATALOG_COLUMNS_RAW = [
    "stationId",
    "stationName",
    "stationCode",
    "createdAt",
    "address",
    "latitude",
    "longtitude",
    "status",
]


@pytest.fixture
def write_measurement_csv(tmp_path):
    """``make(name, rows, station="QN_TEST_KHIXQU") -> Path``.

    Mỗi ``row`` là dict ``{"getTime": "2025-01-01T01:00:00", "CO": "3500", ...}``; ô không có
    trong dict để trống. Ghi ``utf-8-sig`` như tệp thật.
    """

    def make(name: str, rows: list[dict], station: str = "QN_TEST_KHIXQU") -> Path:
        extra: list[str] = []
        for r in rows:
            for k in r:
                if k not in META_COLUMNS and k not in extra:
                    extra.append(k)
        path = tmp_path / name
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(META_COLUMNS + extra)
            for r in rows:
                w.writerow(
                    ["2.8E+28", station, f"Quảng Ninh: {station} (KK)", r["getTime"]]
                    + [r.get(c, "") for c in extra]
                )
        return path

    return make


@pytest.fixture
def write_catalog_csv(tmp_path):
    """``make(name, rows, lon_column="longtitude") -> Path``; ``row`` là dict theo cột nguồn."""

    def make(name: str, rows: list[dict], lon_column: str = "longtitude") -> Path:
        header = [lon_column if c == "longtitude" else c for c in CATALOG_COLUMNS_RAW]
        path = tmp_path / name
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(header)
            for r in rows:
                w.writerow([r.get(c, "") for c in CATALOG_COLUMNS_RAW])
        return path

    return make


@pytest.fixture
def station_batch():
    """Mã batch ngẫu nhiên; xóa mọi object S3 của test (RAW và Parquet) sau khi chạy."""
    import uuid

    from co2.storage import get_filesystem

    batch = f"vtest{uuid.uuid4().hex[:8]}"
    yield batch
    fs = get_filesystem()
    fs.invalidate_cache()
    for p in (f"raw/stations/{batch}", f"processed/_test_{batch}"):
        if fs.exists(p):
            fs.rm(p, recursive=True)
