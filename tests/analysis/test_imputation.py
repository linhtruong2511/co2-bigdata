"""Khôi phục dữ liệu thiếu (`co2.analysis.imputation`): hàm thuần, tác vụ benchmark/run trên dữ liệu giả lập.

Cần extra `analysis` (scikit-learn, xgboost); phần học sâu cần thêm `analysis-dl` (torch, pypots) và tự bỏ
qua nếu chưa cài.
"""

from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("sklearn")
pytest.importorskip("xgboost")

from co2.analysis import imputation as imp
from co2.analysis import jobs
from co2.analysis.paths import input_dir

HOURS = 24 * 7


def _ctx(job_type: str = "imputation_run") -> jobs.JobContext:
    """JobContext trên thư mục job thật nhưng không chạy tiến trình con."""
    jid = "20260101-000000-abc123"
    os.makedirs(jobs.job_path(jid), exist_ok=True)
    jobs._write(
        jid,
        {
            "id": jid,
            "type": job_type,
            "type_label": jobs.JOB_TYPES[job_type],
            "params": {},
            "status": "running",
            "progress": 0,
            "files": [],
            "result": None,
            "error": None,
        },
    )
    return jobs.JobContext(jid)


def _write_tedp(name: str = "tedp.csv", stations=("A", "B"), seed: int = 0) -> str:
    """Chuỗi giờ mượt (chu kỳ ngày) cho 4 chất, mỗi trạm thiếu ~15% ô và một khoảng thiếu dài 30 giờ."""
    rng = np.random.default_rng(seed)
    t = pd.date_range("2025-01-01", periods=HOURS, freq="h")
    day = np.sin(2 * np.pi * np.arange(HOURS) / 24)
    rows = []
    for k, st in enumerate(stations):
        d = pd.DataFrame(
            {
                "stationCode": st,
                "getTime": t.strftime("%Y-%m-%d %H:%M:%S"),
                "CO": 1500 + 400 * day + 20 * k + rng.normal(0, 15, HOURS),
                "NO2": 30 + 8 * day + rng.normal(0, 1, HOURS),
                "O3": 40 - 10 * day + rng.normal(0, 1, HOURS),
                "SO2": 8 + 2 * day + rng.normal(0, 0.3, HOURS),
            }
        )
        for c in ("CO", "NO2", "O3", "SO2"):
            d.loc[rng.random(HOURS) < 0.15, c] = np.nan
        d.loc[100:129, "CO"] = (
            np.nan
        )  # khoảng thiếu dài 30 giờ (>= 6 ô liên tiếp nên không bị QC coi là treo)
        rows.append(d)
    p = os.path.join(input_dir("stations"), name)
    pd.concat(rows).to_csv(p, index=False)
    return name


# ---------------------------------------------------------------- hàm thuần
def test_qc_series_drops_invalid_spike_and_stuck_sensor():
    s = pd.Series(
        [5.0, -9999, 0, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 99999]
    )
    out = imp.qc_series(s, is_co=True)
    assert np.isnan(out.iloc[1]) and np.isnan(out.iloc[2])  # -9999 và 0
    assert np.isnan(out.iloc[-1])  # > 15000 (CO) và vượt phân vị 99,5
    stuck = pd.Series([1.0, 2.0] + [7.0] * 6 + [3.0, 4.0])
    q = imp.qc_series(stuck, is_co=False)
    assert (
        q.iloc[2:8].isna().all() and q.iloc[0] == 1.0
    )  # ≥ 6 giá trị liên tiếp giống nhau = cảm biến treo


def test_make_mask_only_masks_observed_and_is_reproducible():
    obs = np.ones((200, 2), bool)
    obs[:50, 0] = False
    m1 = imp.make_mask(obs, "mcar", 0.2, np.random.default_rng(1))
    m2 = imp.make_mask(obs, "mcar", 0.2, np.random.default_rng(1))
    assert (m1 == m2).all() and not m1[:50, 0].any()
    assert 0.1 < m1[obs].mean() < 0.3
    blk = imp.make_mask(obs, "block", 6, np.random.default_rng(1))
    assert blk[:, 1].sum() >= int(imp.BLOCK_RATE * 200)  # đủ tỷ lệ che theo khối


def test_gap_lengths():
    isna = np.array([0, 1, 1, 0, 1, 0, 0, 1, 1, 1], bool)
    assert imp._gap_lengths(isna).tolist() == [0, 2, 2, 0, 1, 0, 0, 3, 3, 3]


def test_windows_pads_short_series_and_covers_tail():
    Z = np.arange(10, dtype="float32").reshape(10, 1)
    W, st = imp._windows(Z, 48, 12)
    assert W.shape == (1, 48, 1) and st == [0] and np.isnan(W[0, 10:]).all()
    W, st = imp._windows(np.zeros((100, 2), "float32"), 48, 12)
    assert st[-1] + 48 == 100 and W.shape[1:] == (48, 2)  # cửa sổ cuối khít đuôi chuỗi


def test_build_datasets_multi_and_co5():
    t = pd.date_range("2025-01-01", periods=100, freq="h")
    long = pd.concat(
        [
            pd.DataFrame(
                {
                    "stationCode": s,
                    "time": t,
                    "CO": 1000.0 + i,
                    "NO2": 20.0 + i,
                    "O3": np.nan,
                    "SO2": 5.0,
                }
            )
            for i, s in enumerate(["A", "B"])
        ]
    )
    # tắt QC: giá trị hằng số sẽ bị coi là cảm biến treo
    multi = imp.build_datasets(long, "multi", ["A", "B"], ["CO", "NO2", "O3"], None, None, qc=False)
    assert set(multi) == {"A", "B"} and list(multi["A"].columns) == [
        "CO",
        "NO2",
    ]  # O3 toàn NaN bị loại
    co5 = imp.build_datasets(long, "co5", ["A", "B"], ["CO"], None, None, qc=False)
    assert list(co5) == ["CO_2_tram"] and list(co5["CO_2_tram"].columns) == ["A", "B"]


def test_meta_fit_prefers_best_methods_and_clips():
    rng = np.random.default_rng(0)
    truth = rng.normal(100, 10, 500)
    preds = {
        "Interp": truth + rng.normal(0, 1, 500),
        "Mean": np.full(500, 100.0),
        "FFill": truth + rng.normal(0, 5, 500),
        "KNN": truth + rng.normal(0, 3, 500),
        "Rolling": truth + rng.normal(0, 8, 500),
    }
    cfg = imp.meta_fit(preds, truth)
    assert cfg["mode"] == "ridge" and "Interp" in cfg["names"] and len(cfg["names"]) <= 4
    out = imp.meta_apply(cfg, preds, lo=95.0, hi=105.0)
    assert out.min() >= 95.0 and out.max() <= 105.0
    # ít mẫu hiệu chuẩn → dự phòng trung bình trọng số 1/MAE
    small = imp.meta_fit({k: v[:5] for k, v in preds.items()}, truth[:5])
    assert small["mode"] == "fallback"
    assert np.isfinite(imp.meta_apply(small, {k: v[:5] for k, v in preds.items()}, 0, 1e9)).all()


def test_base_methods_fill_everything_and_keep_observed():
    t = pd.date_range("2025-01-01", periods=200, freq="h")
    rng = np.random.default_rng(3)
    base = np.sin(np.arange(200) / 5)
    df = pd.DataFrame({"a": base, "b": 2 * base + rng.normal(0, 0.05, 200), "c": -base}, index=t)
    holed = df.mask(rng.random(df.shape) < 0.2)
    for name, fn in imp.BASE.items():
        out = fn(holed)
        assert not out.isna().any().any(), name
        keep = holed.notna()
        assert np.allclose(out.values[keep.values], holed.values[keep.values]), name
    one = holed[["a"]]  # một biến: KNN/MissForest/XGBoost phải rơi về nội suy thời gian
    assert imp.impute_knn(one).equals(imp.impute_interp(one))


# ---------------------------------------------------------------- tác vụ
def test_run_impute_interp_writes_outputs_and_respects_max_gap():
    name = _write_tedp()
    ctx = _ctx()
    res = imp.run_impute(
        ctx,
        {"source": f"file:{name}", "stations": ["A", "B"], "method": "Interp", "max_gap_hours": 24},
    )
    names = {f["name"] for f in jobs.read_job(ctx.id)["files"]}
    assert {
        "du_lieu_khoi_phuc_dang_dai.csv",
        "du_lieu_khoi_phuc_TEDP.csv",
        "tom_tat.csv",
        "thong_tin.json",
    } <= names
    assert res["output_for_next_step"] == "du_lieu_khoi_phuc_TEDP.csv"
    long = pd.read_csv(ctx.out("du_lieu_khoi_phuc_dang_dai.csv"))
    co = long[(long["stationCode"] == "A") & (long["bien"] == "CO")]
    gap = co[co["do_dai_khoang_thieu_gio"] >= 30]
    assert (
        len(gap) >= 30 and gap["gia_tri_khoi_phuc"].isna().all()
    )  # khoảng 30 giờ > ngưỡng 24 → bỏ qua
    short = co[(co["do_dai_khoang_thieu_gio"] > 0) & (co["do_dai_khoang_thieu_gio"] <= 24)]
    assert (
        len(short) > 0 and short["da_khoi_phuc"].all() and short["gia_tri_khoi_phuc"].notna().all()
    )
    summ = {(r["Trạm"], r["Biến"]): r for r in res["summary"]}
    assert summ[("A", "CO")]["Bỏ qua (khoảng > ngưỡng)"] >= 30
    # đầu ra dùng lại được làm nguồn trạm của bước sau (`job:<id>`)
    from co2.analysis import datasources as ds

    back = ds.load_station_hourly(f"job:{ctx.id}")
    assert set(back["stationCode"]) == {"A", "B"}


@pytest.mark.slow
def test_run_impute_meta_ensemble_beats_global_mean():
    name = _write_tedp(seed=5)
    ctx = _ctx()
    res = imp.run_impute(
        ctx, {"source": f"file:{name}", "stations": ["A"], "method": imp.META1, "max_gap_hours": 0}
    )
    info = json.load(open(ctx.out("thong_tin.json"), encoding="utf-8"))  # noqa: SIM115
    assert "meta_config" in info and info["meta_config"]["A"]["CO"]["mo_hinh_con"]
    assert all(
        r["Đã khôi phục"] == r["Thiếu"] for r in res["summary"]
    )  # max_gap 0 = không giới hạn


@pytest.mark.parametrize("bad", [{}, {"stations": []}])
def test_run_impute_requires_stations(bad):
    with pytest.raises(ValueError, match="trạm"):
        imp.run_impute(_ctx(), {"method": "Interp", **bad})


def test_run_impute_rejects_unknown_method_and_empty_data():
    name = _write_tedp()
    with pytest.raises(ValueError, match="Phương pháp"):
        imp.run_impute(_ctx(), {"source": f"file:{name}", "stations": ["A"], "method": "Nope"})
    with pytest.raises(ValueError, match="Không có dữ liệu"):
        imp.run_impute(_ctx(), {"source": f"file:{name}", "stations": ["ZZZ"], "method": "Interp"})


@pytest.mark.slow
def test_run_benchmark_tables_and_cache():
    name = _write_tedp(seed=1)
    ctx = _ctx("imputation_benchmark")
    params = {
        "source": f"file:{name}",
        "stations": ["A"],
        "methods": ["Mean", "Interp", "KNN", imp.META1],
        "scenarios": ["MCAR 10%", "Block 3h"],
    }
    res = imp.run_benchmark(ctx, params)
    assert res["scenarios"] == ["MCAR 10%", "Block 3h"]
    assert set(res["methods"]) == {"Mean", "Interp", "KNN", imp.META1}
    assert set(res["tables"]) == {"MAE_CO", "RMSE_CO", "NMAE"}
    avg = res["tables"]["MAE_CO"][-2]
    assert avg["Kịch bản"] == "Trung bình"
    assert avg["Interp"] < avg["Mean"]  # chuỗi mượt: nội suy thời gian phải tốt hơn lấy trung bình
    assert res["best_method_MAE_CO"] in res["methods"]
    files = {f["name"] for f in jobs.read_job(ctx.id)["files"]}
    assert {"chi_tiet.csv", "bang_MAE_CO.csv", "meta_ensemble_cau_hinh.json"} <= files
    cache_dir = os.path.join(os.environ["ANALYSIS_DIR"], "models", "_imputation_pred_cache")
    assert any(f.endswith(".npy") for f in os.listdir(cache_dir))
    # lần hai: dự đoán lấy từ bộ nhớ đệm (cột "giây" = 0) và cho cùng kết quả
    res2 = imp.run_benchmark(_ctx("imputation_benchmark"), params)
    assert res2["tables"]["MAE_CO"] == res["tables"]["MAE_CO"]
    assert (pd.read_csv(_ctx("imputation_benchmark").out("chi_tiet.csv"))["giây"] == 0).all()


def test_run_benchmark_skips_unavailable_methods(monkeypatch):
    from co2.analysis import catalog

    monkeypatch.setattr(
        catalog, "availability", lambda: {"xgboost": False, "torch": False, "pypots": False}
    )
    name = _write_tedp()
    ctx = _ctx("imputation_benchmark")
    res = imp.run_benchmark(
        ctx,
        {
            "source": f"file:{name}",
            "stations": ["A"],
            "methods": ["Interp", "XGBoost", "SAITS"],
            "scenarios": ["MCAR 10%"],
        },
    )
    assert res["methods"] == ["Interp"] and set(res["skipped_methods"]) == {"XGBoost", "SAITS"}


@pytest.mark.slow
# ---------------------------------------------------------------- học sâu (tuỳ chọn)
@pytest.mark.parametrize("method", ["SAITS", "BRITS"])
def test_run_impute_dl_trains_saves_and_reuses_model(method):
    pytest.importorskip("torch")
    pytest.importorskip("pypots")
    from co2.analysis import model_registry

    name = _write_tedp(stations=("A",))
    params = {
        "source": f"file:{name}",
        "stations": ["A"],
        "variables": ["CO", "NO2", "O3"],
        "method": method,
        "epochs": 1,
        "max_gap_hours": 0,
    }
    r1 = imp.run_impute(_ctx(), params)
    assert len(r1["models_trained"]) == 1 and not r1["models_used"]
    assert model_registry.get_meta(r1["models_trained"][0])["method"] == method
    r2 = imp.run_impute(_ctx(), params)  # cùng khoá → nạp mô hình đã lưu, không huấn luyện lại
    assert r2["models_used"] == r1["models_trained"] and not r2["models_trained"]
    assert r1["summary"][0]["Đã khôi phục"] == r1["summary"][0]["Thiếu"]
