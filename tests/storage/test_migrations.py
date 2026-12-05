"""Test migration Alembic trên CSDL tạm (không đụng CSDL `co2` thật).

Cần `docker compose up -d` trong deploy/. Tài khoản Postgres phải có quyền tạo CSDL
và `CREATE EXTENSION postgis` (tài khoản `POSTGRES_USER` của compose là superuser).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
TABLES = {"raw_files", "products"}


def test_single_head():
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    assert len(script.get_heads()) == 1


def test_upgrade_creates_tables(migrated):
    names = set(inspect(migrated).get_table_names())
    assert TABLES <= names
    assert "alembic_version" in names


def test_upgrade_is_rerunnable(migrated, alembic_config):
    command.upgrade(alembic_config(migrated), "head")  # đã ở head: không làm gì, không lỗi


def test_downgrade_removes_tables(migrated, alembic_config):
    command.downgrade(alembic_config(migrated), "base")
    assert not (TABLES & set(inspect(migrated).get_table_names()))
    command.upgrade(alembic_config(migrated), "head")  # lên lại được


def test_geometry_columns_are_srid_4326(migrated):
    with migrated.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT f_table_name, f_geometry_column, type, srid "
                "FROM geometry_columns WHERE f_table_schema = 'public'"
            )
        ).all()
    got = {(r[0], r[1]): (r[2], r[3]) for r in rows}
    assert got == {
        ("raw_files", "footprint"): ("POLYGON", 4326),
        ("products", "bbox"): ("POLYGON", 4326),
    }


def test_spatial_indexes_are_gist(migrated):
    with migrated.connect() as conn:
        defs = " ".join(
            conn.execute(
                text("SELECT indexdef FROM pg_indexes WHERE schemaname = 'public'")
            ).scalars()
        )
    for idx in ("idx_raw_files_footprint", "idx_products_bbox"):
        assert f"{idx} ON public." in defs
    assert defs.count("USING gist") == 2


def test_models_match_migrations(migrated):
    """Sửa `models.py` mà quên sinh migration (hoặc ngược lại) thì test này đỏ."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from geoalchemy2 import alembic_helpers

    from co2.storage.models import Base

    with migrated.connect() as conn:
        ctx = MigrationContext.configure(
            conn,
            opts={
                "compare_type": True,
                "compare_server_default": True,
                "include_object": alembic_helpers.include_object,
            },
        )
        assert compare_metadata(ctx, Base.metadata) == []


RAW = {
    "source": "oco2",
    "product": "OCO2_L2_Lite_FP",
    "version": "v11.2r",
    "file_name": "oco2_LtCO2_200101_B11014Ar_x.nc4",
    "object_key": "raw/oco2/v11.2r/2020/01/01/oco2_LtCO2_200101_B11014Ar_x.nc4",
}
INSERT_RAW = text(
    "INSERT INTO raw_files (source, product, version, file_name, object_key) "
    "VALUES (:source, :product, :version, :file_name, :object_key)"
)


def test_raw_files_defaults_and_idempotent_key(migrated):
    with migrated.begin() as conn:
        conn.execute(INSERT_RAW, RAW)
        status, ingested = conn.execute(text("SELECT status, ingested_at FROM raw_files")).one()
        assert status == "REGISTERED" and ingested is not None

    with pytest.raises(IntegrityError), migrated.begin() as conn:
        conn.execute(INSERT_RAW, RAW)  # cùng (source, product, version, file_name)

    # Khác phiên bản → bản ghi khác (khóa gồm version).
    with migrated.begin() as conn:
        conn.execute(INSERT_RAW, {**RAW, "version": "v11.3r"})
        assert conn.execute(text("SELECT count(*) FROM raw_files")).scalar_one() == 2


@pytest.mark.parametrize(
    "extra",
    [
        {"status": "UNKNOWN"},  # ngoài tập trạng thái
        {"status": "REJECTED"},  # REJECTED phải có lý do
        {"time_start": "2020-01-02", "time_end": "2020-01-01"},  # kết thúc trước bắt đầu
    ],
)
def test_raw_files_constraints(migrated, extra):
    cols = ", ".join([*RAW, *extra])
    vals = ", ".join(f":{k}" for k in [*RAW, *extra])
    with pytest.raises(IntegrityError), migrated.begin() as conn:
        conn.execute(text(f"INSERT INTO raw_files ({cols}) VALUES ({vals})"), {**RAW, **extra})


def test_raw_files_rejected_with_reason_ok(migrated):
    with migrated.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO raw_files (source, product, version, file_name, object_key, status, "
                "reject_reason) VALUES ('oco2', 'p', 'v1', 'f', 'k', 'REJECTED', 'thieu bien')"
            )
        )


POLYGON_4326 = "ST_GeomFromText('POLYGON((102 8, 110 8, 110 24, 102 24, 102 8))', {srid})"


def test_raw_files_footprint_spatial_query(migrated):
    with migrated.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO raw_files (source, product, version, file_name, object_key, footprint)"
                f" VALUES ('oco2', 'p', 'v1', 'f', 'k', {POLYGON_4326.format(srid=4326)})"
            )
        )
    with migrated.connect() as conn:
        n = conn.execute(
            text(
                "SELECT count(*) FROM raw_files "
                "WHERE footprint && ST_MakeEnvelope(105, 10, 106, 11, 4326)"
            )
        ).scalar_one()
    assert n == 1


def test_raw_files_footprint_rejects_wrong_geometry_type_and_srid(migrated):
    bad = [
        "ST_SetSRID(ST_MakePoint(105.8, 21.0), 4326)",  # không phải Polygon
        POLYGON_4326.format(srid=3857),  # sai SRID
    ]
    for geom in bad:
        with pytest.raises(Exception, match="(?i)geometry|srid"), migrated.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO raw_files (source, product, version, file_name, object_key, "
                    f"footprint) VALUES ('oco2', 'p', 'v1', 'f', 'k', {geom})"
                )
            )


INSERT_PRODUCT = text(
    "INSERT INTO products (product_type, time, model_name, model_version, object_key, "
    "publish_status, geonode_id, stats) VALUES ('xco2_daily', '2020-01-01', 'idw', '1', :key, "
    ":status, :gid, '{\"min\": 400}')"
)


def test_products_idempotent_key_and_default_status(migrated):
    with migrated.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO products (product_type, time, model_name, model_version, object_key) "
                "VALUES ('xco2_daily', '2020-01-01', 'idw', '1', 'products/a.tif')"
            )
        )
        assert conn.execute(text("SELECT publish_status FROM products")).scalar_one() == (
            "NOT_SELECTED"
        )
    with pytest.raises(IntegrityError), migrated.begin() as conn:
        conn.execute(INSERT_PRODUCT, {"key": "products/b.tif", "status": "PENDING", "gid": None})


@pytest.mark.parametrize(
    ("status", "gid"),
    [("BOGUS", None), ("PUBLISHED", None)],  # trạng thái lạ; PUBLISHED mà thiếu geonode_id
)
def test_products_publish_constraints(migrated, status, gid):
    with pytest.raises(IntegrityError), migrated.begin() as conn:
        conn.execute(INSERT_PRODUCT, {"key": "products/c.tif", "status": status, "gid": gid})


def test_products_published_with_geonode_id_ok(migrated):
    with migrated.begin() as conn:
        conn.execute(INSERT_PRODUCT, {"key": "products/d.tif", "status": "PUBLISHED", "gid": 42})
