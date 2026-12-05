"""Test ghi idempotent `raw_files` / `products` (cần Postgres thật qua docker compose)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime

import pytest
from shapely import from_wkt
from shapely.geometry import Polygon, box
from sqlalchemy import text

from co2.storage.catalog import Registered, register_raw_file, upsert_product

pytestmark = pytest.mark.integration

RAW = {
    "source": "oco2",
    "product": "OCO2_L2_Lite_FP",
    "version": "11.2r",
    "file_name": "oco2_LtCO2_200101_B11014Ar_x.nc4",
    "object_key": "raw/oco2/v11.2r/2020/01/01/oco2_LtCO2_200101_B11014Ar_x.nc4",
}
PRODUCT = {
    "product_type": "xco2_daily",
    "time": date(2020, 1, 1),
    "model_name": "idw",
    "model_version": "1",
    "object_key": "products/xco2/daily/2020/01/xco2_20200101_midw.tif",
}


def _count(engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


# ---------------------------------------------------------------- raw_files


def test_register_raw_file_twice_does_not_duplicate(migrated):
    first = register_raw_file(**RAW, engine=migrated)
    second = register_raw_file(**RAW, engine=migrated)
    assert first.created and not second.created
    assert first.id == second.id
    assert _count(migrated, "raw_files") == 1


def test_register_raw_file_normalizes_version(migrated):
    """`11.2r`, `v11.2r`, `V11.2r` là cùng một khóa; DB lưu `v11.2r`."""
    ids = {
        register_raw_file(**{**RAW, "version": v}, engine=migrated).id
        for v in ("11.2r", "v11.2r", "V11.2r")
    }
    assert len(ids) == 1
    with migrated.connect() as conn:
        assert conn.execute(text("SELECT version FROM raw_files")).scalar_one() == "v11.2r"


def test_register_raw_file_keeps_original_on_conflict(migrated):
    """Dữ liệu gốc bất biến: đăng ký lại với giá trị khác không ghi đè bản đầu."""
    register_raw_file(**RAW, checksum="aaa", size_bytes=10, engine=migrated)
    again = register_raw_file(**RAW, checksum="bbb", size_bytes=99, engine=migrated)
    assert not again.created
    with migrated.connect() as conn:
        checksum, size = conn.execute(text("SELECT checksum, size_bytes FROM raw_files")).one()
    assert (checksum, size) == ("aaa", 10)


def test_register_raw_file_different_key_is_new_row(migrated):
    a = register_raw_file(**RAW, engine=migrated)
    b = register_raw_file(**{**RAW, "version": "11.3r"}, engine=migrated)
    c = register_raw_file(**{**RAW, "file_name": "other.nc4"}, engine=migrated)
    assert len({a.id, b.id, c.id}) == 3
    assert _count(migrated, "raw_files") == 3


def test_register_raw_file_stores_optional_fields(migrated):
    t0 = datetime(2020, 1, 1, tzinfo=UTC)
    t1 = datetime(2020, 1, 2, tzinfo=UTC)
    register_raw_file(
        **RAW,
        time_start=t0,
        time_end=t1,
        footprint=box(102, 8, 110, 24),
        size_bytes=123,
        checksum="abc",
        engine=migrated,
    )
    with migrated.connect() as conn:
        row = conn.execute(
            text(
                "SELECT time_start, time_end, ST_AsText(footprint), ST_SRID(footprint), "
                "size_bytes, checksum, status FROM raw_files"
            )
        ).one()
    assert row[0] == t0 and row[1] == t1
    assert from_wkt(row[2]).equals(box(102, 8, 110, 24)) and row[3] == 4326
    assert row[4:] == (123, "abc", "REGISTERED")


def test_register_raw_file_rejected_needs_reason(migrated):
    with pytest.raises(Exception, match="(?i)ck_raw_files_reject_reason"):
        register_raw_file(**RAW, status="REJECTED", engine=migrated)
    r = register_raw_file(**RAW, status="REJECTED", reject_reason="thieu bien", engine=migrated)
    assert r.created


def test_register_raw_file_rejects_non_polygon(migrated):
    from shapely.geometry import Point

    with pytest.raises(Exception, match="(?i)geometry"):
        register_raw_file(**RAW, footprint=Point(105, 21), engine=migrated)


def test_register_raw_file_concurrent_same_key(migrated):
    """8 luồng đăng ký cùng một tệp: đúng 1 dòng, đúng 1 luồng báo `created`."""
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: register_raw_file(**RAW, engine=migrated), range(8)))
    assert _count(migrated, "raw_files") == 1
    assert sum(r.created for r in results) == 1
    assert len({r.id for r in results}) == 1


# ---------------------------------------------------------------- products


def test_upsert_product_twice_does_not_duplicate(migrated):
    first = upsert_product(**PRODUCT, engine=migrated)
    second = upsert_product(**PRODUCT, engine=migrated)
    assert first == Registered(first.id, True)
    assert second == Registered(first.id, False)
    assert _count(migrated, "products") == 1


def test_upsert_product_updates_generated_columns(migrated):
    upsert_product(**PRODUCT, resolution_deg=0.1, stats={"min": 400}, engine=migrated)
    new_key = "products/xco2/daily/2020/01/xco2_20200101_midw_rerun.tif"
    upsert_product(
        **{**PRODUCT, "object_key": new_key},
        resolution_deg=0.25,
        bbox=box(102, 8, 110, 24),
        stats={"min": 401, "max": 420},
        engine=migrated,
    )
    with migrated.connect() as conn:
        key, res, stats, bbox = conn.execute(
            text("SELECT object_key, resolution_deg, stats, ST_AsText(bbox) FROM products")
        ).one()
    assert key == new_key and res == pytest.approx(0.25)
    assert stats == {"min": 401, "max": 420}
    assert from_wkt(bbox).equals(box(102, 8, 110, 24))


def test_upsert_product_preserves_publish_state(migrated):
    """Chạy lại pipeline không được làm mất trạng thái đã publish lên GeoNode."""
    p = upsert_product(**PRODUCT, engine=migrated)
    with migrated.begin() as conn:
        conn.execute(
            text("UPDATE products SET publish_status='PUBLISHED', geonode_id=42 WHERE id=:i"),
            {"i": p.id},
        )
        created_at = conn.execute(text("SELECT created_at FROM products")).scalar_one()

    again = upsert_product(**{**PRODUCT, "object_key": "products/new.tif"}, engine=migrated)
    assert not again.created
    with migrated.connect() as conn:
        status, gid, key, created_after = conn.execute(
            text("SELECT publish_status, geonode_id, object_key, created_at FROM products")
        ).one()
    assert (status, gid, key) == ("PUBLISHED", 42, "products/new.tif")
    assert created_after == created_at


def test_upsert_product_different_model_is_new_row(migrated):
    a = upsert_product(**PRODUCT, engine=migrated)
    b = upsert_product(**{**PRODUCT, "model_name": "kriging"}, engine=migrated)
    c = upsert_product(**{**PRODUCT, "model_version": "2"}, engine=migrated)
    d = upsert_product(**{**PRODUCT, "time": date(2020, 1, 2)}, engine=migrated)
    assert len({a.id, b.id, c.id, d.id}) == 4
    assert all(x.created for x in (a, b, c, d))


def test_upsert_product_concurrent_same_key(migrated):
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: upsert_product(**PRODUCT, engine=migrated), range(8)))
    assert _count(migrated, "products") == 1
    assert sum(r.created for r in results) == 1


def test_upsert_product_rejects_non_polygon_bbox(migrated):
    with pytest.raises(Exception, match="(?i)geometry"):
        upsert_product(**PRODUCT, bbox=Polygon([(0, 0), (1, 1), (1, 0)]).centroid, engine=migrated)
