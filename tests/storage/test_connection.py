"""Test tích hợp: cần `docker compose up -d` trong deploy/ (Postgres + SeaweedFS thật)."""

import uuid

import pytest

from co2.storage import BUCKETS, check_postgres, check_s3, get_engine, get_filesystem

pytestmark = pytest.mark.integration


def test_postgres_has_postgis():
    assert check_postgres(get_engine())  # vd "3.5 USE_GEOS=1 ..."


def test_postgres_connects_to_co2_db():
    with get_engine().connect() as conn:
        assert conn.exec_driver_sql("SELECT current_database()").scalar_one() == "co2"


def test_all_buckets_exist():
    assert check_s3(get_filesystem()) == []


def test_s3_roundtrip_in_tmp_bucket():
    fs = get_filesystem()
    path = f"tmp/test_connection/{uuid.uuid4().hex}.bin"
    payload = b"co2-storage-roundtrip"
    try:
        fs.pipe_file(path, payload)
        assert fs.cat_file(path) == payload
        assert fs.info(path)["size"] == len(payload)
    finally:
        fs.rm(path)
    assert not fs.exists(path)


def test_buckets_constant_matches_architecture():
    assert set(BUCKETS) == {"raw", "processed", "products", "models", "tmp"}
