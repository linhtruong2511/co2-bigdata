"""Kiem thu M1.4 (Station Normalizer) bang du lieu tong hop."""
import json
from datetime import date

import pandas as pd
import pytest

import config as cfg
from normalizers import station as ns

HEADER = "stationId,stationCode,stationName,getTime,{cols}\n"


def write_csv(tmp_path, code, day, cols, rows):
    """rows: list[(hh, [values...])]"""
    d = tmp_path / f"{code}_{day:%Y%m%d}.csv"
    lines = [HEADER.format(cols=",".join(cols)).rstrip("\n")]
    for hh, vals in rows:
        lines.append(f"1,{code},x,{day:%Y-%m-%d}T{hh:02d}:00:00," + ",".join(vals))
    d.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return d


def test_every_param_has_qc_entry():
    assert set(cfg.STATION_PARAMS.values()) <= set(cfg.STATION_QC)


def test_utc_conversion_and_long_format(tmp_path):
    f = write_csv(tmp_path, "AAA", date(2025, 1, 1), ["NO2", "CO"], [(1, ["20.5", "1.2"])])
    m, st = ns.normalize_file(f)
    assert st["n_rows"] == 2
    assert set(m["parameter"]) == {"no2", "co"}
    assert str(m["time"].iloc[0]) == "2024-12-31 18:00:00+00:00"       # 01:00 UTC+7 -> 18:00Z hom truoc
    assert dict(zip(m["parameter"], m["unit"])) == {"no2": "ug/m3", "co": "mg/m3"}
    assert (m["station_id"] == "AAA").all()


def test_missing_tokens_and_nonnumeric_are_dropped(tmp_path):
    f = write_csv(tmp_path, "AAA", date(2025, 1, 1), ["NO2", "SO2", "O3"],
                  [(1, ["NaN", "", "abc"]), (2, ["3", "4", "5"])])
    m, st = ns.normalize_file(f)
    assert st["n_rows"] == 3 and st["n_non_numeric_dropped"] == 1


def test_duplicate_humidity_columns_keep_first(tmp_path):
    f = write_csv(tmp_path, "AAA", date(2025, 1, 1), ["Độ ẩm", "RH"], [(1, ["80", "10"])])
    m, _ = ns.normalize_file(f)
    assert len(m) == 1 and m["value"].iloc[0] == 80


def test_qc_levels_and_met_group_rule(tmp_path):
    f = write_csv(tmp_path, "AAA", date(2025, 1, 1),
                  ["CO", "Tốc độ gió", "Áp suất khí quyển", "Nhiệt độ", "NO2"],
                  [(1, ["1.2", "2", "1010", "25", "10"]),        # binh thuong
                   (2, ["100", "2", "1010", "25", "10"]),         # CO 100 -> nghi ngo
                   (3, ["2500", "115", "1010", "25", "10"]),      # CO 2500, gio 115 -> loai
                   (4, ["1.2", "2", "0.005", "25", "10"])])       # ap suat hong -> nhom khi tuong nghi ngo
    m, _ = ns.normalize_file(f)
    g = lambda hh, p: int(m[(m["time"].dt.hour == (hh - 7) % 24) & (m["parameter"] == p)]["qc_flag"].iloc[0])
    assert [g(1, "co"), g(2, "co"), g(3, "co")] == [0, 1, 2]
    assert g(3, "wind_speed") == 2 and g(1, "wind_speed") == 0
    assert g(4, "pressure") == 2
    assert g(4, "temperature") == 1 and g(4, "wind_speed") == 1    # quy tac nhom
    assert g(4, "no2") == 0 and g(4, "co") == 0                    # khong anh huong khi o nhiem


def test_unit_override_scales_value(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "STATION_UNIT_OVERRIDES", {("AAA", "pm10"): 1000.0})
    f = write_csv(tmp_path, "AAA", date(2025, 1, 1), ["PM-10"], [(1, ["0.02"])])
    m, _ = ns.normalize_file(f)
    assert m["value"].iloc[0] == pytest.approx(20.0)


def test_norm_version_changes_with_rules(monkeypatch):
    v1 = ns.norm_version()
    monkeypatch.setattr(cfg, "STATION_TZ", "UTC")
    assert ns.norm_version() != v1


def test_upsert_is_idempotent_and_overwrites(tmp_path):
    f = write_csv(tmp_path, "AAA", date(2025, 1, 15), ["NO2"], [(1, ["10"]), (2, ["20"])])
    m, _ = ns.normalize_file(f)
    obs = tmp_path / "obs"
    ns.upsert_measurements(m, obs)
    ns.upsert_measurements(m, obs)
    got = pd.read_parquet(obs / "measurements" / "AAA" / "2025-01.parquet")
    assert len(got) == 2
    m2 = m.copy()
    m2["value"] = [11.0, 21.0]
    ns.upsert_measurements(m2, obs)
    got = pd.read_parquet(obs / "measurements" / "AAA" / "2025-01.parquet")
    assert len(got) == 2 and sorted(got["value"]) == [11.0, 21.0]


def test_month_boundary_goes_to_utc_month(tmp_path):
    f = write_csv(tmp_path, "AAA", date(2025, 2, 1), ["NO2"], [(1, ["10"]), (12, ["12"])])
    m, _ = ns.normalize_file(f)
    ns.upsert_measurements(m, tmp_path / "obs")
    months = sorted(p.stem for p in (tmp_path / "obs" / "measurements" / "AAA").glob("*.parquet"))
    assert months == ["2025-01", "2025-02"]          # 01:00 local = 31/01 18:00Z


def test_run_updates_manifest_and_skips(tmp_path):
    raw = tmp_path / "raw"
    day = date(2025, 3, 1)
    d = raw / "station" / "1.0" / "2025" / "03" / "01"
    d.mkdir(parents=True)
    f = write_csv(d, "AAA", day, ["NO2"], [(5, ["10"])])
    manifest = {"station/1.0/" + f.name: {"status": "REGISTERED", "file_name": f.name}}
    r1 = ns.run(manifest, "station", "1.0", day, day, raw, tmp_path / "obs", verbose=False)
    assert r1["files"] == 1 and manifest["station/1.0/" + f.name]["normalized"]["rows"] == 1
    r2 = ns.run(manifest, "station", "1.0", day, day, raw, tmp_path / "obs", verbose=False)
    assert r2["files"] == 0 and r2["skipped"] == 1
    r3 = ns.run(manifest, "station", "1.0", day, day, raw, tmp_path / "obs", force=True, verbose=False)
    assert r3["files"] == 1
    assert len(pd.read_parquet(tmp_path / "obs" / "measurements" / "AAA" / "2025-02.parquet")) == 1


def test_build_stations(tmp_path):
    c = tmp_path / "cat.csv"
    c.write_text(
        "stationId,stationName,stationCode,createdAt,address,latitude,longtitude,status\n"
        '2.8E+28,"Hà Nội: Trạm A (LCS)",A1,2025-10-30T03:11:49,,21.0,105.8,0\n'
        "2.8E+28,Đà Nẵng: Trạm B (KK),B1,,addr,16.0,,4\n"
        "2.8E+28,Nơi khác,C1,,,50.0,105.0,4\n", encoding="utf-8-sig")
    st = ns.build_stations(c).set_index("station_id")
    assert st.loc["A1", "geom_wkt"] == "POINT(105.8 21.0)" and bool(st.loc["A1", "active"])
    assert st.loc["A1", "province"] == "Hà Nội" and st.loc["A1", "station_type"] == "LCS"
    assert st.loc["B1", "coord_status"] == "missing" and pd.isna(st.loc["B1", "latitude"])
    assert not bool(st.loc["B1", "active"])
    assert st.loc["C1", "coord_status"] == "out_of_bounds" and pd.isna(st.loc["C1", "geom_wkt"])
    assert pd.isna(st.loc["C1", "province"])
