"""Nội suy bản đồ CO2 (`co2.analysis.mapping`): IDW/Kriging, hiệu chỉnh lớp XCO2, kiểm định LOSO, GeoTIFF/PNG."""

from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("matplotlib")
pytest.importorskip("pykrige")
rasterio = pytest.importorskip("rasterio")

from co2.analysis import jobs, mapping
from co2.analysis.paths import input_dir

PERIOD = "Q1-2025"


def _ctx(job_id: str = "20260101-000000-map001") -> jobs.JobContext:
    os.makedirs(jobs.job_path(job_id), exist_ok=True)
    jobs._write(
        job_id,
        {
            "id": job_id,
            "type": "co2_map",
            "type_label": jobs.JOB_TYPES["co2_map"],
            "params": {},
            "status": "running",
            "progress": 0,
            "files": [],
            "result": None,
            "error": None,
        },
    )
    return jobs.JobContext(job_id)


def _source_job(job_id: str, fname: str, df: pd.DataFrame, period: str = "quarter") -> None:
    """Kết quả giả của tác vụ trước (CO→CO2 hoặc XCO2→CO2) để bản đồ đọc lại."""
    ctx = _ctx(job_id)
    df.to_csv(ctx.out(fname), index=False, encoding="utf-8-sig")
    jobs.update_job(job_id, status="completed", result={"period": period})


def _stations(n: int = 6) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    lon, lat = rng.uniform(105.0, 105.5, n), rng.uniform(20.8, 21.3, n)
    return pd.DataFrame(
        {
            "ky": PERIOD,
            "stationCode": [f"S{i}" for i in range(n)],
            "lon": lon,
            "lat": lat,
            "CO2_tb": 420 + 30 * (lon - 105.0) + rng.normal(0, 1, n),  # gradient theo kinh độ
        }
    )


def _xco2_layer(n: int = 25) -> pd.DataFrame:
    rng = np.random.default_rng(1)
    return pd.DataFrame(
        {
            "ky": PERIOD,
            "lon": rng.uniform(105.0, 105.5, n),
            "lat": rng.uniform(20.8, 21.3, n),
            "co2_from_xco2": 400 + rng.normal(0, 2, n),
        }
    )


def test_idw_grid_matches_point_and_exact_at_samples():
    lons, lats = np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0])
    vals, w = np.array([10.0, 20.0, 30.0]), np.ones(3)
    xs, ys = np.array([0.0, 0.5, 1.0]), np.array([1.0, 0.0])
    g = mapping.idw_grid(lons, lats, vals, w, xs, ys, 2.0)
    assert g.shape == (2, 3)
    assert g[1, 0] == pytest.approx(10.0, abs=1e-4)  # đúng tại điểm mẫu (0,0)
    assert g[0, 0] == pytest.approx(30.0, abs=1e-4)  # (0,1)
    assert g[1, 1] == pytest.approx(mapping.idw_point(0.5, 0.0, lons, lats, vals, w, 2.0))
    # trọng số 0 loại hẳn điểm đó
    w0 = np.array([1.0, 1.0, 0.0])
    assert mapping.idw_point(0.0, 0.9, lons, lats, vals, w0, 2.0) < 25


def test_xco2_layer_modes():
    st = pd.DataFrame({"lon": [105.0, 105.2], "lat": [21.0, 21.0], "val": [440.0, 450.0]})
    xq = pd.DataFrame(
        {"lon": [105.01, 105.9], "lat": [21.0, 21.0], "co2_from_xco2": [400.0, 410.0]}
    )
    _, _, v, w = mapping._xco2_layer(st, xq, "raw", 1.0)
    assert v.tolist() == [400.0, 410.0] and w.tolist() == [1.0, 1.0]
    _, _, v, _ = mapping._xco2_layer(st, xq, "anom", 0.5)
    assert v.mean() == pytest.approx(445.0)  # đưa về mức nền của trạm
    lon, _, v, w = mapping._xco2_layer(st, xq, "anom_far", 0.5)
    assert len(lon) == 1 and lon[0] == 105.9 and w.tolist() == [0.5]  # chỉ giữ ô cách trạm > 20 km
    assert all(len(a) == 0 for a in mapping._xco2_layer(st, xq, "none", 1.0))


def test_run_map_requires_some_input_and_data_in_region():
    with pytest.raises(ValueError, match="ít nhất một lớp"):
        mapping.run_map(_ctx(), {})
    _source_job("20260101-000000-st0001", "CO2_tram_theo_ky.csv", _stations())
    far = {"type": "bbox", "bbox": [0.0, 0.0, 1.0, 1.0]}
    with pytest.raises(ValueError, match="Không có dữ liệu"):
        mapping.run_map(_ctx(), {"station_job": "20260101-000000-st0001", "region": far})


def test_run_map_idw_with_xco2_and_loso():
    _source_job("20260101-000000-st0001", "CO2_tram_theo_ky.csv", _stations())
    _source_job("20260101-000000-xc0001", "CO2_tu_XCO2.csv", _xco2_layer())
    ctx = _ctx()
    res = mapping.run_map(
        ctx,
        {
            "station_job": "20260101-000000-st0001",
            "xco2_job": "20260101-000000-xc0001",
            "method": "idw",
            "xco2_mode": "anom",
            "grid_deg": 0.05,
        },
    )
    assert res["periods"] == [PERIOD] and res["xco2_mode"] == "anom" and len(res["maps"]) == 1
    m = res["maps"][0]
    assert m["Phương pháp"] == "idw" and m["Số điểm"] == 6 + 25
    with rasterio.open(ctx.out(m["file"])) as src:
        a = src.read(1)
        assert src.crs.to_string() == "EPSG:4326" and np.isfinite(a).all()
        assert src.res[0] == pytest.approx(0.05)
        assert 400 < a.min() and a.max() < 440  # IDW không vượt khoảng giá trị đầu vào
    assert os.path.getsize(ctx.out(m["png"])) > 1000
    # LOSO: 6 trạm × 1 kỳ, đủ cả 4 cấu hình
    assert res["loso"] is not None
    assert [r["Cấu hình"] for r in res["loso"]] == [
        "Chỉ trạm",
        "Trạm + XCO2 (raw)",
        "Trạm + XCO2 (anom)",
        "Trạm + XCO2 (anom_far)",
    ]
    assert all(r["Số lượt trạm-kỳ"] == 6 for r in res["loso"])
    assert res["loso"][0]["Thay đổi so với chỉ trạm (%)"] == 0.0
    files = {f["name"] for f in jobs.read_job(ctx.id)["files"]}
    assert {"thong_ke_ban_do.csv", "kiem_dinh_LOSO.csv", "kiem_dinh_LOSO_chi_tiet.csv"} <= files


def test_run_map_kriging_and_both_write_uncertainty():
    _source_job("20260101-000000-st0001", "CO2_tram_theo_ky.csv", _stations(8))
    ctx = _ctx()
    res = mapping.run_map(
        ctx,
        {"station_job": "20260101-000000-st0001", "method": "both", "grid_deg": 0.1, "loso": False},
    )
    assert {m["Phương pháp"] for m in res["maps"]} == {"idw", "kriging"}
    assert res["loso"] is None
    files = {f["name"] for f in jobs.read_job(ctx.id)["files"]}
    assert f"CO2_{PERIOD}_kriging_SD.tif" in files  # Kriging có thêm bản đồ độ lệch chuẩn
    assert f"CO2_{PERIOD}_idw_SD.tif" not in files


def test_run_map_region_mask_and_ground_mobile():
    _source_job("20260101-000000-st0001", "CO2_tram_theo_ky.csv", _stations())
    t = pd.date_range("2025-02-01", periods=8, freq="h")
    pd.DataFrame(
        {
            "lon": np.linspace(105.05, 105.45, 8),
            "lat": np.linspace(20.85, 21.25, 8),
            "CO": 1.0,
            "co2": 430.0,
            "datetime": t.strftime("%Y-%m-%d %H:%M"),
        }
    ).to_csv(os.path.join(input_dir("ground_mobile"), "g.csv"), index=False)
    # vùng = nửa phía tây của khu vực → ô phía đông phải là NaN
    region = {"type": "bbox", "bbox": [105.0, 20.8, 105.25, 21.3]}
    ctx = _ctx()
    res = mapping.run_map(
        ctx,
        {
            "station_job": "20260101-000000-st0001",
            "include_ground": True,
            "region": region,
            "grid_deg": 0.05,
            "loso": False,
        },
    )
    assert res["bbox"] == [105.0, 20.8, 105.25, 21.3]
    assert "thực địa" in res["maps"][0]["Thành phần"]
    with rasterio.open(ctx.out(res["maps"][0]["file"])) as src:
        a = src.read(1)
        assert a.shape == (10, 5) and np.isfinite(a).any()
    assert json.load(open(ctx.out("vung.geojson"), encoding="utf-8"))  # noqa: SIM115


def test_run_map_rejects_mismatched_periods_and_oversized_grid():
    _source_job("20260101-000000-st0001", "CO2_tram_theo_ky.csv", _stations(), period="quarter")
    _source_job("20260101-000000-xc0002", "CO2_tu_XCO2.csv", _xco2_layer(), period="month")
    with pytest.raises(ValueError, match="kỳ khác nhau"):
        mapping.run_map(
            _ctx(), {"station_job": "20260101-000000-st0001", "xco2_job": "20260101-000000-xc0002"}
        )
    with pytest.raises(ValueError, match="quá lớn"):
        mapping.run_map(_ctx(), {"station_job": "20260101-000000-st0001", "grid_deg": 1e-4})


def test_run_map_period_with_too_few_points_is_skipped_then_fails():
    st = _stations(2)  # < 3 điểm
    _source_job("20260101-000000-st0001", "CO2_tram_theo_ky.csv", st)
    with pytest.raises(RuntimeError, match="ít nhất 3 điểm"):
        mapping.run_map(_ctx(), {"station_job": "20260101-000000-st0001", "grid_deg": 0.1})
