"""Test bảng `stations` (danh mục trạm ở Postgres): cần Postgres thật qua docker compose."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from co2.stations.catalog_file import CATALOG_COLUMNS
from co2.storage import mark_has_measurements, upsert_stations

pytestmark = pytest.mark.integration


def _df(*rows: dict) -> pd.DataFrame:
    base = {
        "name": "Quảng Ninh: Trạm (KK)",
        "province": "Quảng Ninh",
        "station_type": "KK",
        "address": None,
        "latitude": 21.0,
        "longitude": 106.7,
        "coord_status": "ok",
        "active": True,
        "status_raw": "0",
    }
    return pd.DataFrame([{**base, **r} for r in rows])[CATALOG_COLUMNS]


def _select(engine, sql: str):
    with engine.connect() as conn:
        return conn.execute(text(sql)).all()


def test_upsert_inserts_and_sets_geom(migrated):
    df = _df(
        {"station_code": "OK_KHI"},
        {
            "station_code": "NOLOC_KHI",
            "latitude": np.nan,
            "longitude": np.nan,
            "coord_status": "missing",
            "province": None,
        },
    )
    assert upsert_stations(df, engine=migrated) == 2
    rows = _select(
        migrated,
        "SELECT station_code, ST_X(geom), ST_Y(geom), geom IS NULL, province, has_measurements "
        "FROM stations ORDER BY station_code",
    )
    assert rows[0][0] == "NOLOC_KHI" and rows[0][3] is True and rows[0][4] is None
    assert rows[1][:3] == ("OK_KHI", pytest.approx(106.7), pytest.approx(21.0))
    assert rows[1][5] is False


def test_upsert_idempotent_and_updates(migrated):
    upsert_stations(_df({"station_code": "A_KHI"}), engine=migrated)
    upsert_stations(_df({"station_code": "A_KHI"}), engine=migrated)
    assert _select(migrated, "SELECT count(*) FROM stations")[0][0] == 1
    upsert_stations(
        _df({"station_code": "A_KHI", "name": "Tên mới", "active": False}), engine=migrated
    )
    assert _select(migrated, "SELECT name, active FROM stations")[0] == ("Tên mới", False)


def test_upsert_keeps_has_measurements(migrated):
    upsert_stations(_df({"station_code": "A_KHI"}), engine=migrated)
    mark_has_measurements(["A_KHI"], engine=migrated)
    upsert_stations(_df({"station_code": "A_KHI", "name": "Đổi tên"}), engine=migrated)
    assert _select(migrated, "SELECT has_measurements FROM stations")[0][0] is True


def test_mark_has_measurements_returns_unknown(migrated):
    upsert_stations(_df({"station_code": "A_KHI"}, {"station_code": "B_KHI"}), engine=migrated)
    unknown = mark_has_measurements(["A_KHI", "B_KHI", "LA_KHI"], engine=migrated)
    assert unknown == {"LA_KHI"}
    assert _select(migrated, "SELECT count(*) FROM stations WHERE has_measurements")[0][0] == 2


def test_coord_status_check_constraint(migrated):
    with pytest.raises(IntegrityError):
        upsert_stations(_df({"station_code": "A_KHI", "coord_status": "xyz"}), engine=migrated)
