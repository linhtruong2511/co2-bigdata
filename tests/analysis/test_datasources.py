"""Nguồn dữ liệu đầu vào: CSV tải lên, kho trạm Parquet (giả), XCO2, máy cầm tay."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from co2.analysis import datasources as ds
from co2.analysis.paths import input_dir, job_dir


def _write(kind: str, name: str, text: str, encoding="utf-8") -> str:
    p = f"{input_dir(kind)}/{name}"
    with open(p, "w", encoding=encoding, newline="\n") as f:
        f.write(text)
    return p


# ---------------------------------------------------------------- trạm từ CSV tải lên
TEDP = (
    "stationCode,getTime,CO,NO2,O3,SO2\n"
    "A,2025-01-01 00:00:00,1000,10,20,5\n"
    "A,2025-01-01 01:00:00,1100,,21,6\n"
    "B,2025-01-01 00:00:00,2000,30,,7\n"
)


def test_station_file_source_and_filters():
    _write("stations", "tedp.csv", TEDP)
    d = ds.load_station_hourly("file:tedp.csv")
    assert list(d.columns) == ["stationCode", "time", "CO", "NO2", "O3", "SO2"]
    assert len(d) == 3
    assert len(ds.load_station_hourly("file:tedp.csv", stations=["B"])) == 1
    assert len(ds.load_station_hourly("file:tedp.csv", start="2025-01-01 01:00")) == 1
    assert len(ds.load_station_hourly("file:tedp.csv", end="2025-01-01 00:00")) == 2


def test_station_file_missing_pollutant_becomes_nan():
    _write("stations", "co.csv", "stationCode,getTime,CO\nA,2025-01-01 00:00:00,5\n")
    d = ds.load_station_hourly("file:co.csv")
    assert d["NO2"].isna().all() and d["CO"].tolist() == [5]


def test_station_file_requires_code_and_time():
    _write("stations", "bad.csv", "x,y\n1,2\n")
    with pytest.raises(ValueError, match="stationCode"):
        ds.load_station_hourly("file:bad.csv")


def test_station_file_cache_is_reused_then_refreshed():
    p = _write("stations", "c.csv", TEDP)
    ds.load_station_hourly("file:c.csv")
    cache = input_dir("stations") + "/.cache/c.csv.parquet"
    import os

    assert os.path.exists(cache)
    names = [f["name"] for f in ds.list_input_files("stations")]
    assert names == ["c.csv"]  # thư mục .cache không bị liệt kê như file người dùng
    os.utime(p, (os.path.getmtime(cache) + 10,) * 2)  # CSV mới hơn cache → đọc lại
    assert len(ds.load_station_hourly("file:c.csv")) == 3


def test_station_unknown_source():
    with pytest.raises(ValueError, match="không hợp lệ"):
        ds.load_station_hourly("ftp:x")
    with pytest.raises(FileNotFoundError):
        ds.load_station_hourly("file:khong_co.csv")


def test_job_source_and_listing():
    import os

    d = job_dir() + "/20260101-000000-aaaaaa"
    os.makedirs(d)
    with open(d + "/du_lieu_khoi_phuc_TEDP.csv", "w", encoding="utf-8") as f:
        f.write(TEDP)
    assert len(ds.load_station_hourly("job:20260101-000000-aaaaaa")) == 3
    ids = [s["id"] for s in ds.list_station_sources()]
    assert ids == ["db", "job:20260101-000000-aaaaaa"]


def test_list_station_sources_db_availability(monkeypatch):
    assert ds.list_station_sources()[0] == {
        "id": "db",
        "label": "Kho dữ liệu trạm của nền tảng (Parquet trên S3)",
        "available": False,
    }
    monkeypatch.setattr(ds, "_station_parquet_files", lambda: ["x"])
    assert ds.list_station_sources()[0]["available"] is True


# ---------------------------------------------------------------- kho trạm (Parquet dạng dọc)
def _long(station, rows):
    return pd.DataFrame(rows, columns=["time", "parameter", "value", "qc_flag"]).assign(
        station_id=station
    )


@pytest.fixture
def fake_store(monkeypatch):
    t0 = pd.Timestamp("2025-03-01 00:00", tz="UTC")
    frames = {
        "processed/stations/measurements/station_id=S1/part-0.parquet": _long(
            "S1",
            [
                (t0, "co", 1000.0, 0),
                (t0, "no2", 10.0, 0),
                (t0, "wind_speed", 2.0, 0),
                (t0 + pd.Timedelta(hours=1), "co", 1200.0, 1),
                (t0 + pd.Timedelta(hours=2), "co", 9999.0, 2),  # bị loại (qc 2)
            ],
        ),
        "processed/stations/measurements/station_id=S2/part-0.parquet": _long(
            "S2", [(t0, "co", 3000.0, 0), (t0, "o3", 40.0, 0)]
        ),
    }
    monkeypatch.setattr(ds, "_station_parquet_files", lambda: sorted(frames))
    monkeypatch.setattr(
        "co2.storage.parquet_io.read_parquet",
        lambda path, columns=None: frames[path][columns].copy(),
    )
    return frames


def test_db_source_pivots_and_filters_qc(fake_store):
    d = ds.load_station_hourly("db")
    s1 = d[d["stationCode"] == "S1"].set_index("time")
    assert len(s1) == 2  # qc=2 bị bỏ; wind_speed không phải chất ô nhiễm
    assert s1["CO"].tolist() == [1000.0, 1200.0]
    assert s1["NO2"].iloc[0] == 10.0 and np.isnan(s1["NO2"].iloc[1])
    assert d["time"].dt.tz is None  # giờ UTC không múi giờ, giống legacy
    assert set(d.columns) == {"stationCode", "time", "CO", "NO2", "O3", "SO2"}
    assert d[d["stationCode"] == "S2"]["O3"].iloc[0] == 40.0


def test_db_source_max_qc_and_station_filter_and_dates(fake_store):
    assert len(ds.load_station_hourly("db", max_qc=2)[lambda x: x["stationCode"] == "S1"]) == 3
    assert set(ds.load_station_hourly("db", stations=["S2"])["stationCode"]) == {"S2"}
    only_late = ds.load_station_hourly("db", start="2025-03-01 01:00")
    assert only_late["CO"].tolist() == [1200.0]
    assert len(ds.load_station_hourly("db", end="2025-03-01 00:00")) == 2


def test_db_source_empty_store_raises():
    with pytest.raises(RuntimeError, match="chưa có số đo"):
        ds.load_station_hourly("db")


def test_station_inventory(fake_store, monkeypatch):
    monkeypatch.setattr(
        ds,
        "load_station_meta",
        lambda: pd.DataFrame(
            {"stationCode": ["S1"], "name": ["Trạm 1"], "lat": [21.0], "lon": [105.0]}
        ),
    )
    inv = ds.station_inventory("db").set_index("stationCode")
    assert inv.loc["S1", "n"] == 2 and inv.loc["S1", "n_CO"] == 2 and inv.loc["S1", "n_NO2"] == 1
    assert inv.loc["S1", "co_cover"] == 1.0 and inv.loc["S1", "lat"] == 21.0
    assert np.isnan(inv.loc["S2", "lat"])  # trạm không có toạ độ vẫn được liệt kê


# ---------------------------------------------------------------- toạ độ trạm
def test_station_meta_csv_variants_and_dedupe():
    _write("station_meta", "m.csv", "stationCode,latitude,longtitude\nA,21.0,105.0\nB,x,106\n")
    _write("station_meta", "m2.csv", "code,lat,lon,name\nA,22.0,105.5,Trạm A\nC,10,100,C\n")
    _write("station_meta", "khong_hop_le.csv", "foo,bar\n1,2\n")
    m = ds.load_station_meta().set_index("stationCode")
    assert set(m.index) == {"A", "C"}  # B hỏng toạ độ bị bỏ; file lạ bị bỏ qua
    assert m.loc["A", "lat"] == 22.0  # file sau ghi đè file trước


def test_station_meta_from_db_then_csv_override(monkeypatch):
    monkeypatch.setattr(
        ds,
        "_db_station_meta",
        lambda: pd.DataFrame(
            {"stationCode": ["A", "D"], "name": ["a", "d"], "lat": [1.0, 2.0], "lon": [3.0, 4.0]}
        ),
    )
    _write("station_meta", "m.csv", "stationCode,latitude,longitude\nA,9,9\n")
    m = ds.load_station_meta().set_index("stationCode")
    assert m.loc["A", "lat"] == 9 and m.loc["D", "lat"] == 2.0


def test_station_meta_empty():
    assert ds.load_station_meta().empty


# ---------------------------------------------------------------- máy cầm tay
def test_ground_mobile_requires_file():
    with pytest.raises(FileNotFoundError):
        ds.load_ground_mobile()


GM = (
    "STT,lon,lat,CO,co2,T,RH,WS,Thời gian,Ngày tháng\n"
    "1,105.8,21.0,1.5,450,30,70,2,22h40,2025-01-10\n"
    "2,105.9,21.1,2.0,2501,31,71,2,23h,2025-01-10\n"  # chạm trần thang đo
    "3,105.9,21.1,2.0,,31,71,2,23h,2025-01-10\n"  # thiếu CO2 → bỏ
)


def test_ground_mobile_parsing_saturation_and_time():
    _write("ground_mobile", "a.csv", GM)
    gm = ds.load_ground_mobile()
    assert len(gm) == 1 and gm["co2"].iloc[0] == 450
    assert gm["datetime"].iloc[0] == pd.Timestamp("2025-01-10 22:40")
    full = ds.load_ground_mobile(drop_saturated=False)
    assert len(full) == 2 and full["saturated"].tolist() == [False, True]


def test_ground_mobile_merges_files_and_datetime_column():
    _write("ground_mobile", "a.csv", GM)
    _write("ground_mobile", "b.csv", "lon,lat,CO,co2,datetime\n105,21,1,420,2025-02-01 08:00\n")
    gm = ds.load_ground_mobile()
    assert len(gm) == 2 and gm["STT"].astype(str).str.contains("@").all()
    assert set(gm["file"]) == {"a.csv", "b.csv"}


# ---------------------------------------------------------------- XCO2
XC = (
    "source,time,latitude,longitude,xco2,quality_flag\n"
    "OCO-2,2025-01-01 05:00:00,21,105,410.5,0\n"
    "OCO2,2025-01-01 05:00:01,21.1,105.1,411,1\n"
    "GOSAT,2025-01-02 05:00:00,15,108,409,0\n"
    "OCO-2,2025-01-02 05:00:00,15,108,999,0\n"  # ngoài (300, 500) → bỏ
    "OCO-2,2025-01-01 05:00:00,21,105,410.5,0\n"  # trùng → bỏ
)


def test_xco2_csv_filters():
    _write("xco2", "x.csv", XC)
    x = ds.load_xco2()
    assert len(x) == 3 and set(x["source"]) == {"OCO-2", "GOSAT"}  # "OCO2" chuẩn hoá thành "OCO-2"
    assert {"year", "month", "day"} <= set(x.columns)
    assert set(ds.load_xco2(["OCO-2"])["source"]) == {"OCO-2"}
    assert len(ds.load_xco2(good_quality_only=True)) == 2
    assert len(ds.load_xco2(bbox=[107, 14, 109, 16])) == 1
    assert len(ds.load_xco2(start="2025-01-02")) == 1


def test_xco2_numeric_epoch_time():
    _write(
        "xco2", "e.csv", "time,latitude,longitude,xco2\n1735707600,21,105,410\n"
    )  # 2025-01-01 05:00 UTC
    x = ds.load_xco2()
    assert (
        x["time"].iloc[0] == pd.Timestamp("2025-01-01 05:00:00") and x["source"].iloc[0] == "OCO-2"
    )


def test_xco2_missing_raises():
    with pytest.raises(FileNotFoundError, match="XCO2"):
        ds.load_xco2()
    with pytest.raises(FileNotFoundError):
        ds.load_xco2(origin="parquet")  # kho giả rỗng


def test_xco2_inventory():
    _write("xco2", "x.csv", XC)
    inv = ds.xco2_inventory()
    assert inv["csv"][0]["rows"] == 5 and inv["csv"][0]["sources"]["OCO-2"] == 3
    assert inv["parquet"] == {"OCO-2": 0, "GOSAT-2": 0, "ACOS GOSAT": 0, "OCO-3": 0}


def test_lake_file_window_includes_next_day_file(monkeypatch, real_lake_files):
    """Tệp ngày D có thể chứa sounding 23:59:59 của D-1 → cửa sổ tệp nới 1 ngày ở cuối."""
    import types

    names = [
        f"processed/soundings/source=oco2/year=2025/month=01/part-202501{d:02d}.parquet"
        for d in (1, 2, 3, 4, 5)
    ]
    fs = types.SimpleNamespace(
        invalidate_cache=lambda p: None, find=lambda p: [*names, "x/_SUCCESS"]
    )
    monkeypatch.setattr(ds, "_fs", lambda: fs)
    got = [n[-16:-8] for n in real_lake_files("OCO-2", "2025-01-02", "2025-01-03")]
    assert got == ["20250102", "20250103", "20250104"]
    assert (
        len(real_lake_files("OCO-2", None, None)) == 5
    )  # không giới hạn: mọi tệp .parquet, bỏ _SUCCESS


def test_qlabel():
    s = pd.Series(pd.to_datetime(["2025-01-15", "2025-05-01", "2025-12-31"]))
    assert ds.qlabel(s).tolist() == ["Q1-2025", "Q2-2025", "Q4-2025"]


def test_satellite_names_cover_every_sounding_source():
    for key, label in {
        "OCO2": "OCO-2",
        "OCO-2": "OCO-2",
        "GOSAT2": "GOSAT-2",
        "ACOS": "ACOS GOSAT",
        "ACOSGOSAT": "ACOS GOSAT",
        "OCO3": "OCO-3",
        "OCO-3": "OCO-3",
        "GOSAT": "GOSAT",
    }.items():
        assert ds.SAT_NAMES[key] == label
    assert ds.LAKE_SOURCES == {
        "OCO-2": "oco2",
        "GOSAT-2": "gosat2",
        "ACOS GOSAT": "acos",
        "OCO-3": "oco3",
    }
