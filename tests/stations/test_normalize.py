import pandas as pd
import pytest

from co2.stations.normalize import MEASUREMENT_COLUMNS, normalize_measurements


def _norm(make, rows, **kw):
    return normalize_measurements(make("x.csv", rows, **kw))


def test_timezone_local_to_utc(write_measurement_csv):
    df, _ = _norm(write_measurement_csv, [{"getTime": "2025-01-01T01:00:00", "NO2": "10"}])
    assert df["time"].iloc[0] == pd.Timestamp("2024-12-31 18:00", tz="UTC")
    assert str(df["time"].dtype) == "datetime64[ns, UTC]"
    assert df["station_id"].iloc[0] == "QN_TEST_KHIXQU"


def test_wide_to_long_maps_columns(write_measurement_csv):
    rows = [
        {
            "getTime": "2025-01-01T01:00:00",
            "CO": "1",
            "NO2": "2",
            "Tốc độ gió": "3",
            "Độ ẩm": "80",
        }
    ]
    df, st = _norm(write_measurement_csv, rows)
    assert set(df["parameter"]) == {"co", "no2", "wind_speed", "humidity"}
    assert st.n_rows == len(df) == 4
    assert list(df.columns) == MEASUREMENT_COLUMNS


def test_rh_column_maps_to_humidity(write_measurement_csv):
    df, _ = _norm(write_measurement_csv, [{"getTime": "2025-01-01T01:00:00", "RH": "70"}])
    assert set(df["parameter"]) == {"humidity"}


def test_missing_tokens_produce_no_row(write_measurement_csv):
    rows = [{"getTime": "2025-01-01T01:00:00", "NO2": "", "O3": "NaN", "SO2": "abc", "NO": "5"}]
    df, st = _norm(write_measurement_csv, rows)
    assert set(df["parameter"]) == {"no"}
    assert st.n_non_numeric == 1


def test_duplicates_keep_last(write_measurement_csv):
    rows = [
        {"getTime": "2025-01-01T01:00:00", "NO2": "1"},
        {"getTime": "2025-01-01T01:00:00", "NO2": "2"},
    ]
    df, st = _norm(write_measurement_csv, rows)
    assert len(df) == 1
    assert df["value"].iloc[0] == 2
    assert st.n_dup_dropped == 1


def test_unknown_column_ignored(write_measurement_csv):
    rows = [{"getTime": "2025-01-01T01:00:00", "Wind Spd (sai)": "3", "NO2": "1"}]
    df, st = _norm(write_measurement_csv, rows)
    assert set(df["parameter"]) == {"no2"}
    assert st.ignored_columns == ("Wind Spd (sai)",)


def test_co_unit_fixed_per_local_day(write_measurement_csv):
    rows = [
        {"getTime": "2025-01-01T01:00:00", "CO": "3500"},
        {"getTime": "2025-01-01T02:00:00", "CO": "3600"},
        {"getTime": "2025-01-01T03:00:00", "CO": "3400"},
        {"getTime": "2025-03-01T01:00:00", "CO": "1.1"},
        {"getTime": "2025-03-01T02:00:00", "CO": "1.2"},
        {"getTime": "2025-03-01T03:00:00", "CO": "1.0"},
    ]
    df, st = _norm(write_measurement_csv, rows)
    assert list(df["value"]) == pytest.approx([3500, 3600, 3400, 1100, 1200, 1000])
    assert list(df["value_raw"]) == pytest.approx([3500, 3600, 3400, 1.1, 1.2, 1.0])
    assert set(df["unit"]) == {"ug/m3"}
    assert st.n_unit_fixed == 3


def test_co_unit_day_is_local_date(write_measurement_csv):
    # Theo ngày UTC ba dòng này cùng một ngày (trung vị 1.2) nên dòng 3500 bị nhân nhầm.
    rows = [
        {"getTime": "2025-02-28T23:00:00", "CO": "3500"},
        {"getTime": "2025-03-01T00:00:00", "CO": "1.1"},
        {"getTime": "2025-03-01T01:00:00", "CO": "1.2"},
    ]
    df, st = _norm(write_measurement_csv, rows)
    assert list(df["value"]) == pytest.approx([3500, 1100, 1200])
    assert st.n_unit_fixed == 2


def test_qc_flags(write_measurement_csv):
    rows = [
        {"getTime": "2025-01-01T01:00:00", "CO": "20000"},
        {"getTime": "2025-01-02T01:00:00", "CO": "40000"},
        {"getTime": "2025-01-03T01:00:00", "CO": "-9999"},
        {"getTime": "2025-01-04T01:00:00", "NO2": "600"},
        {"getTime": "2025-01-05T01:00:00", "NO2": "10001"},
        {"getTime": "2025-01-06T01:00:00", "NO2": "100"},
    ]
    df, st = _norm(write_measurement_csv, rows)
    flags = {(r.parameter, r.value_raw): r.qc_flag for r in df.itertuples()}
    assert flags == {
        ("co", 20000.0): 1,
        ("co", 40000.0): 2,
        ("co", -9999.0): 2,
        ("no2", 600.0): 1,
        ("no2", 10001.0): 2,
        ("no2", 100.0): 0,
    }
    assert str(df["qc_flag"].dtype) == "int8"
    assert (st.n_flag1, st.n_flag2) == (2, 3)


def test_pressure_fault_marks_met_group(write_measurement_csv):
    rows = [
        {"getTime": "2025-01-01T01:00:00", "Áp suất khí quyển": "0", "Nhiệt độ": "25"},
        {"getTime": "2025-01-01T02:00:00", "Áp suất khí quyển": "1010", "Nhiệt độ": "25"},
    ]
    df, _ = _norm(write_measurement_csv, rows)
    t = df.set_index(["parameter", df["time"].dt.hour])["qc_flag"]
    assert t[("pressure", 18)] == 2
    assert t[("temperature", 18)] >= 1
    assert t[("temperature", 19)] == 0


def test_bad_time_rows_dropped(write_measurement_csv):
    rows = [
        {"getTime": "không phải ngày", "NO2": "1"},
        {"getTime": "2025-01-01T01:00:00", "NO2": "2"},
    ]
    df, st = _norm(write_measurement_csv, rows)
    assert len(df) == 1
    assert st.n_bad_time == 1


def test_multiple_stations_in_file_raises(tmp_path):
    p = tmp_path / "m.csv"
    p.write_text(
        "stationId,stationCode,stationName,getTime,NO2\n"
        "1,A_KHI,a,2025-01-01T01:00:00,1\n"
        "1,B_KHI,b,2025-01-01T02:00:00,2\n",
        encoding="utf-8-sig",
    )
    with pytest.raises(ValueError, match="nhiều trạm"):
        normalize_measurements(p)


@pytest.mark.parametrize("missing", ["stationCode", "getTime"])
def test_missing_required_column_raises(tmp_path, missing):
    cols = [c for c in ("stationCode", "getTime", "NO2") if c != missing]
    p = tmp_path / "m.csv"
    p.write_text(",".join(cols) + "\n" + ",".join("1" for _ in cols) + "\n", encoding="utf-8-sig")
    with pytest.raises(ValueError, match=missing):
        normalize_measurements(p)


def test_empty_file_returns_empty_frame(write_measurement_csv):
    df, st = _norm(write_measurement_csv, [])
    assert list(df.columns) == MEASUREMENT_COLUMNS
    assert len(df) == 0
    assert st.n_rows == 0


def test_co_ambiguous_day_is_flagged_suspect(write_measurement_csv):
    """Ngày trung vị ngay trên ngưỡng 20 (không quy đổi) → giá trị ~21 µg/m³ là phi thực tế."""
    rows = [{"getTime": f"2025-04-11T0{h}:00:00", "CO": "21.3"} for h in range(1, 6)]
    df, st = _norm(write_measurement_csv, rows)
    assert st.n_unit_fixed == 0 and set(df["qc_flag"]) == {1}


def test_co_plausible_values_keep_flag_zero(write_measurement_csv):
    rows = [{"getTime": f"2025-01-01T0{h}:00:00", "CO": "850"} for h in range(1, 4)]
    df, _ = _norm(write_measurement_csv, rows)
    assert set(df["qc_flag"]) == {0}
