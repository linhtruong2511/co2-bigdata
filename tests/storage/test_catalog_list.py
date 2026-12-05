"""Test `list_raw_files` (cần Postgres thật qua docker compose)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from co2.storage.catalog import list_raw_files, register_raw_file

pytestmark = pytest.mark.integration


def _reg(engine, name, day, *, version="11.3r", source="oco2", status="REGISTERED"):
    start = datetime(day.year, day.month, day.day, 0, 30, tzinfo=UTC) if day else None
    return register_raw_file(
        source=source,
        product="OCO2_L2_Lite_FP",
        version=version,
        file_name=name,
        object_key=f"raw/{source}/x/{name}",
        time_start=start,
        time_end=None if start is None else start + timedelta(hours=22),
        size_bytes=10,
        checksum="c" * 64,
        status=status,
        reject_reason="hong" if status == "REJECTED" else None,
        engine=engine,
    ).id


@pytest.fixture
def catalog(migrated):
    ids = {
        "a": _reg(migrated, "a.nc4", date(2020, 1, 1)),
        "b": _reg(migrated, "b.nc4", date(2020, 1, 2)),
        "c": _reg(migrated, "c.nc4", date(2020, 1, 3)),
        "d_old_version": _reg(migrated, "a.nc4", date(2020, 1, 1), version="11.2r"),
        "e_rejected": _reg(migrated, "e.nc4", date(2020, 1, 2), status="REJECTED"),
        "f_no_time": _reg(migrated, "f.nc4", None, status="REJECTED"),
        "g_station": _reg(migrated, "g.csv", date(2020, 1, 2), source="station"),
    }
    return migrated, ids


def _names(rows):
    return [r.file_name for r in rows]


def test_no_filter_returns_everything(catalog):
    engine, ids = catalog
    assert len(list_raw_files(engine=engine)) == len(ids)


def test_filter_by_source_product_version(catalog):
    engine, _ = catalog
    rows = list_raw_files(source="oco2", product="OCO2_L2_Lite_FP", version="v11.2r", engine=engine)
    assert _names(rows) == ["a.nc4"] and rows[0].version == "v11.2r"
    # version được chuẩn hóa: không có 'v' vẫn khớp
    same = list_raw_files(source="oco2", version="11.2r", engine=engine)
    assert [r.id for r in same] == [r.id for r in rows]


def test_filter_by_status(catalog):
    engine, _ = catalog
    rows = list_raw_files(source="oco2", status="REJECTED", engine=engine)
    assert sorted(_names(rows)) == ["e.nc4", "f.nc4"]
    assert next(r for r in rows if r.file_name == "f.nc4").reject_reason == "hong"


def test_date_range_is_inclusive_on_both_ends(catalog):
    engine, _ = catalog
    kw = {"source": "oco2", "version": "11.3r", "status": "REGISTERED", "engine": engine}
    assert _names(list_raw_files(start=date(2020, 1, 2), end=date(2020, 1, 2), **kw)) == ["b.nc4"]
    assert _names(list_raw_files(start=date(2020, 1, 1), end=date(2020, 1, 3), **kw)) == [
        "a.nc4",
        "b.nc4",
        "c.nc4",
    ]
    assert _names(list_raw_files(start=date(2020, 1, 3), **kw)) == ["c.nc4"]  # chỉ một đầu
    assert _names(list_raw_files(end=date(2020, 1, 1), **kw)) == ["a.nc4"]
    assert list_raw_files(start=date(2021, 1, 1), **kw) == []


def test_date_filter_excludes_files_without_time(catalog):
    engine, _ = catalog
    rows = list_raw_files(
        source="oco2", start=date(2019, 1, 1), end=date(2030, 1, 1), engine=engine
    )
    assert "f.nc4" not in _names(rows)
    assert "f.nc4" in _names(list_raw_files(source="oco2", engine=engine))  # không lọc ngày thì có


def test_ordered_by_time_then_name_and_record_fields(catalog):
    engine, _ = catalog
    rows = list_raw_files(source="oco2", version="11.3r", status="REGISTERED", engine=engine)
    assert _names(rows) == ["a.nc4", "b.nc4", "c.nc4"]
    r = rows[0]
    assert (r.size_bytes, r.checksum, r.status) == (10, "c" * 64, "REGISTERED")
    assert r.time_start == datetime(2020, 1, 1, 0, 30, tzinfo=UTC)
    assert r.object_key.endswith("a.nc4") and r.ingested_at is not None
