import math

import pandas as pd
import pytest

from co2.stations.catalog_file import CATALOG_COLUMNS, parse_catalog


def _row(
    code="UOBI_KHIXQU", name="Quảng Ninh: UBND TP Uông Bí (KK)", lat="21.0358", lon="106.764", **kw
):
    return {
        "stationId": "2.85053E+28",
        "stationCode": code,
        "stationName": name,
        "latitude": lat,
        "longtitude": lon,
        "status": "0",
        **kw,
    }


def test_columns_and_typo_column(write_catalog_csv):
    df = parse_catalog(write_catalog_csv("c.csv", [_row()]))
    assert list(df.columns) == CATALOG_COLUMNS
    assert df["longitude"].iloc[0] == pytest.approx(106.764)


def test_correctly_spelled_longitude_column(write_catalog_csv):
    p = write_catalog_csv("c.csv", [_row()], lon_column="longitude")
    # tên cột đổi nhưng khóa trong dict vẫn là "longtitude" -> ghi đúng dưới tên mới
    assert parse_catalog(p)["longitude"].iloc[0] == pytest.approx(106.764)


def test_province_and_type(write_catalog_csv):
    rows = [_row(), _row(code="X_KHI", name="Không có dấu hai chấm")]
    df = parse_catalog(write_catalog_csv("c.csv", rows)).set_index("station_code")
    assert df.loc["UOBI_KHIXQU", "province"] == "Quảng Ninh"
    assert df.loc["UOBI_KHIXQU", "station_type"] == "KK"
    assert pd.isna(df.loc["X_KHI", "province"])
    assert pd.isna(df.loc["X_KHI", "station_type"])


def test_active_from_status(write_catalog_csv):
    rows = [_row(code="A_KHI"), _row(code="B_KHI", status="4")]
    df = parse_catalog(write_catalog_csv("c.csv", rows)).set_index("station_code")
    assert bool(df.loc["A_KHI", "active"]) is True
    assert bool(df.loc["B_KHI", "active"]) is False
    assert df.loc["B_KHI", "status_raw"] == "4"


def test_coord_status(write_catalog_csv):
    rows = [
        _row(code="OK_KHI"),
        _row(code="NOLON_KHI", lon=""),
        _row(code="FAR_KHI", lat="40"),
    ]
    df = parse_catalog(write_catalog_csv("c.csv", rows)).set_index("station_code")
    assert df.loc["OK_KHI", "coord_status"] == "ok"
    assert df.loc["NOLON_KHI", "coord_status"] == "missing"
    assert df.loc["FAR_KHI", "coord_status"] == "out_of_bounds"
    for code in ("NOLON_KHI", "FAR_KHI"):
        assert math.isnan(df.loc[code, "latitude"]) and math.isnan(df.loc[code, "longitude"])


def test_duplicate_code_keeps_last(write_catalog_csv):
    rows = [_row(name="Tên cũ"), _row(name="Tên mới")]
    df = parse_catalog(write_catalog_csv("c.csv", rows))
    assert len(df) == 1
    assert df["name"].iloc[0] == "Tên mới"


def test_stationid_column_ignored(write_catalog_csv):
    assert "stationId" not in parse_catalog(write_catalog_csv("c.csv", [_row()])).columns


def test_empty_name_falls_back_to_code_and_empty_code_dropped(write_catalog_csv):
    rows = [_row(code="A_KHI", name=""), _row(code="", name="Không mã")]
    df = parse_catalog(write_catalog_csv("c.csv", rows))
    assert list(df["station_code"]) == ["A_KHI"]
    assert df["name"].iloc[0] == "A_KHI"


@pytest.mark.parametrize("missing", ["stationCode", "stationName"])
def test_missing_required_columns_raises(tmp_path, missing):
    cols = [c for c in ("stationCode", "stationName", "latitude") if c != missing]
    p = tmp_path / "c.csv"
    p.write_text(",".join(cols) + "\n" + ",".join("x" for _ in cols) + "\n", encoding="utf-8-sig")
    with pytest.raises(ValueError, match=missing):
        parse_catalog(p)
