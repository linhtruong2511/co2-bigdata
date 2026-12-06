"""
Chuyển đổi nồng độ (chuyển từ main_v2.py, bai_bao2_bo_sung.py, dl_xco2_baocao.py):

A. CO → CO2 (Bước 3–4 của quy trình)
   - Mô hình học từ dữ liệu máy cầm tay: ln(CO2) = a·CO_ppm + b (log-tuyến tính, hệ số smearing Duan)
     hoặc CO2 = a·CO_ppm + b; CO đầu vào bị chặn trong miền hiệu chuẩn [0, CO_max].
   - Áp dụng cho CO tại trạm (µg/m³ → ppm, 1 ppm ≈ 1145 µg/m³ ở 25 °C) sau kiểm soát chất lượng.
B. XCO2 → CO2 (Bước 1–2)
   - Hiệu chỉnh độ lệch giữa vệ tinh (so với OCO-2), xu thế tăng nền, ghép cặp với điểm đo máy cầm tay.
   - Mô hình: Random Forest (bài báo), Hồi quy tuyến tính, MLP, ResMLP, FT-Transformer.
   - Áp dụng cho XCO2 trong vùng nghiên cứu / khu vực bất kỳ, gộp lưới, xuất điểm + GeoJSON.
"""
import json
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import GroupKFold, KFold

from . import model_registry as R
from .datasources import load_ground_mobile, load_station_hourly, load_station_meta, load_xco2
from .regions import load_region

CO_UGM3_TO_PPM = 1.0 / 1145.0
CO_OUTLIER_PERCENTILE = 0.995
CO_MGM3_THRESHOLD = 20.0
CO_HOURLY_MIN_UGM3 = 50.0
CO_HOURLY_MAX_UGM3 = 15000.0
CO_STUCK_MIN_RECORDS = 6
CO_MONTH_RATIO_MAX = 4.0
DEFAULT_EXCLUDE_STATIONS = ["BN_UBQV_KHI027"]   # 2025 toàn 0; 2026 giá trị tròn/lặp lại (theo main_v2)
RF_PARAMS = dict(n_estimators=300, max_depth=4, min_samples_leaf=5, random_state=42)

XCO2_METHODS = [
    {"id": "RF", "label": "Random Forest (bài báo)", "group": "Học máy"},
    {"id": "LR", "label": "Hồi quy tuyến tính", "group": "Thống kê"},
    {"id": "MLP", "label": "MLP 64-32-16", "group": "Học sâu"},
    {"id": "ResMLP", "label": "ResMLP (khối dư + LayerNorm)", "group": "Học sâu"},
    {"id": "FT", "label": "FT-Transformer", "group": "Học sâu"},
]


def haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = (np.sin(np.radians(lat2 - lat1) / 2) ** 2
         + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0 * np.arcsin(np.sqrt(a))


def period_label(ts: pd.Series, period: str) -> pd.Series:
    if period == "month":
        return ts.dt.strftime("%Y-%m")
    if period == "year":
        return ts.dt.year.astype(str)
    if period == "all":
        return pd.Series("Toàn bộ", index=ts.index)
    return "Q" + ((ts.dt.month - 1) // 3 + 1).astype(str) + "-" + ts.dt.year.astype(str)


def period_mid_decyear(label: str, period: str) -> float:
    if period == "month":
        y, m = map(int, label.split("-"))
        return y + (m - 1) / 12.0 + 15 / 365.0
    if period == "year":
        return int(label) + 0.5
    q, y = label.split("-")
    q, y = int(q[1:]), int(y)
    return y + (3 * (q - 1) + 1) / 12.0 + 15 / 365.0


def _scatter_png(path, y, p, title, xlabel="CO2 đo (ppm)", ylabel="CO2 ước tính (ppm)"):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(5.5, 5))
    ax.scatter(y, p, s=12, alpha=0.6, color="#2a78d6", edgecolor="none")
    lo, hi = float(np.nanmin([y.min(), p.min()])), float(np.nanmax([y.max(), p.max()]))
    ax.plot([lo, hi], [lo, hi], color="#555", lw=1, ls="--")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.set_title(title, fontsize=10)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


# ============================================================================
# A. CO → CO2
# ============================================================================
class COtoCO2Model:
    """CO2 = exp(a·CO + b)·smear (log-tuyến tính) hoặc a·CO + b; CO bị chặn trong [0, co_max]."""

    def __init__(self, form, a, b, smear, co_max):
        self.form, self.a, self.b, self.smear, self.co_max = form, float(a), float(b), float(smear), float(co_max)

    def predict(self, co):
        co = np.clip(np.asarray(co, dtype=float), 0, self.co_max)
        z = self.b + self.a * co
        return np.exp(z) * self.smear if self.form == "loglin" else z

    def formula(self) -> str:
        if self.form == "loglin":
            return f"ln(CO2) = {self.a:.4f}·CO + {self.b:.4f}; CO2 = exp(...)·{self.smear:.4f}; CO ∈ [0, {self.co_max:g}] ppm"
        return f"CO2 = {self.a:.2f}·CO + {self.b:.2f}; CO ∈ [0, {self.co_max:g}] ppm"


def fit_co_model(co, co2, form="loglin") -> COtoCO2Model:
    X = np.asarray(co, dtype=float).reshape(-1, 1)
    y = np.asarray(co2, dtype=float)
    if form == "loglin":
        lin = LinearRegression().fit(X, np.log(y))
        smear = float(np.mean(np.exp(np.log(y) - lin.predict(X))))
    else:
        lin = LinearRegression().fit(X, y)
        smear = 1.0
    return COtoCO2Model(form, lin.coef_[0], lin.intercept_, smear, float(X.max()))


def train_co_model(ctx, params: Dict[str, Any]) -> Dict[str, Any]:
    gm = load_ground_mobile(drop_saturated=params.get("drop_saturated", True))
    gm = gm.dropna(subset=["CO", "co2"])
    gm = gm[(gm["co2"] > 0) & (gm["CO"] >= 0)]
    if params.get("start"):
        gm = gm[gm["datetime"] >= pd.Timestamp(params["start"])]
    if params.get("end"):
        gm = gm[gm["datetime"] <= pd.Timestamp(params["end"])]
    reg = load_region(params.get("region"))
    if reg is not None:
        gm = gm[reg.contains(gm["lon"], gm["lat"]) | (gm["lon"].isna() & params.get("keep_no_xy", True))]
    if len(gm) < 20:
        raise ValueError(f"Chỉ có {len(gm)} điểm đo CO–CO2 hợp lệ, cần ≥ 20")
    ctx.log(f"Dữ liệu máy cầm tay: {len(gm)} điểm (đã loại bản ghi bão hoà ≥ 2400 ppm)")
    co, co2 = gm["CO"].values, gm["co2"].values
    kf = KFold(10, shuffle=True, random_state=42)
    rows, cvp = [], {}
    for form, name in (("linear", "Hồi quy tuyến tính"), ("loglin", "Hồi quy log-tuyến tính")):
        p = np.zeros(len(co2))
        for tr, te in kf.split(co):
            p[te] = fit_co_model(co[tr], co2[tr], form).predict(co[te])
        fit = fit_co_model(co, co2, form)
        cvp[form] = p
        rows.append({"Mô hình": name, "form": form, "n": len(co2),
                     "R2 huấn luyện": round(r2_score(co2, fit.predict(co)), 3),
                     "R2 kiểm định 10 phần": round(r2_score(co2, p), 3),
                     "RMSE (ppm)": round(mean_squared_error(co2, p) ** 0.5, 1),
                     "MAE (ppm)": round(mean_absolute_error(co2, p), 1),
                     "r Pearson": round(float(np.corrcoef(co, co2)[0, 1]), 3),
                     "Công thức": fit.formula()})
        ctx.log(f"  {name}: R2 CV = {rows[-1]['R2 kiểm định 10 phần']}, RMSE = {rows[-1]['RMSE (ppm)']} ppm")
    T = pd.DataFrame(rows)
    T.to_csv(ctx.out("danh_gia_CO_CO2.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file("danh_gia_CO_CO2.csv", "Đánh giá mô hình CO→CO2 (kiểm định 10 phần)")
    form = params.get("form", "loglin")
    model = fit_co_model(co, co2, form)
    _scatter_png(ctx.out("CO_CO2_quan_sat_du_doan.png"), co2, cvp[form],
                 f"CO→CO2 ({form}) – kiểm định 10 phần, n={len(co2)}")
    ctx.add_file("CO_CO2_quan_sat_du_doan.png", "Biểu đồ CO2 đo – CO2 ước tính")
    pd.DataFrame({"STT": gm["STT"], "CO_ppm": co, "CO2_do": co2, "CO2_uoc_tinh_CV": cvp[form]}).to_csv(
        ctx.out("du_doan_kiem_dinh.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file("du_doan_kiem_dinh.csv", "Giá trị dự đoán kiểm định chéo từng điểm")
    key = R.make_key(task="co_co2", form=form, n=len(co2), co=float(np.sum(co)), co2=float(np.sum(co2)))
    mid = R.new_model_dir("co_co2", form, key)
    R.save_object(mid, model)
    row = T[T["form"] == form].iloc[0].to_dict()
    meta = R.save_meta(mid, {"task": "co_co2", "method": form, "key": key, "formula": model.formula(),
                             "metrics": {k: row[k] for k in ("R2 huấn luyện", "R2 kiểm định 10 phần",
                                                              "RMSE (ppm)", "MAE (ppm)")},
                             "n_train": len(co2), "co_max": model.co_max, "source_job": ctx.id})
    ctx.log(f"Đã lưu mô hình {mid}: {model.formula()}")
    return {"model_id": mid, "formula": model.formula(), "table": json.loads(T.to_json(orient="records")),
            "metrics": meta["metrics"]}


def qc_station_co(df: pd.DataFrame, exclude: Optional[List[str]] = None) -> Tuple[pd.Series, pd.DataFrame]:
    """Làm sạch CO trạm (µg/m³) – giống main_v2.qc_station_co."""
    co = df["CO"].where((df["CO"] != -9999) & (df["CO"] >= 0))
    st = df["stationCode"]
    day = df["time"].dt.floor("D")
    ym = df["time"].dt.to_period("M").astype(str)
    reason = pd.Series("", index=df.index)

    def drop(mask, why):
        nonlocal co
        m = mask & co.notna()
        reason[m] = why
        co = co.where(~m)

    if exclude:
        drop(st.isin(exclude), "tram_loai_han")
    g = co.groupby([st, day])
    drop(g.transform("median") == 0, "ngay_trung_vi_0")
    drop((g.transform("count") >= CO_STUCK_MIN_RECORDS) & (g.transform("nunique") == 1), "cam_bien_treo")
    dmed = co.groupby([st, day]).transform("median")
    fixed = (dmed > 0) & (dmed < CO_MGM3_THRESHOLD) & co.notna()
    co = co.where(~fixed, co * 1000.0)
    drop((co < CO_HOURLY_MIN_UGM3) | (co > CO_HOURLY_MAX_UGM3), "ngoai_nguong_gio")
    mmed = co.groupby([st, ym]).transform("median")
    smed = mmed.groupby(st).transform("median")
    ratio = mmed / smed
    drop((ratio > CO_MONTH_RATIO_MAX) | (ratio < 1.0 / CO_MONTH_RATIO_MAX), "thang_lech_manh")
    if co.notna().any():
        drop(co > co.quantile(CO_OUTLIER_PERCENTILE), "tren_P99.5")
    raw = df["CO"].where((df["CO"] != -9999) & (df["CO"] >= 0))
    log = pd.DataFrame({"stationCode": st, "thang": ym, "raw": raw, "clean": co, "sua_mg": fixed, "ly_do": reason})
    out = log.groupby(["stationCode", "thang"]).agg(n_goc=("raw", "count"), n_sach=("clean", "count"),
                                                     trung_vi_goc=("raw", "median"), trung_vi_sach=("clean", "median"),
                                                     n_sua_mg=("sua_mg", "sum")).reset_index()
    why = log[log["ly_do"] != ""].groupby(["stationCode", "thang", "ly_do"]).size().unstack(fill_value=0)
    if len(why):
        out = out.merge(why.reset_index(), on=["stationCode", "thang"], how="left").fillna(0)
    return co, out


def _get_co_model(ctx, model_id: Optional[str]) -> Tuple[COtoCO2Model, Dict[str, Any]]:
    if model_id:
        meta = R.get_meta(model_id)
        if not meta:
            raise FileNotFoundError(f"Không tìm thấy mô hình {model_id}")
    else:
        ms = R.list_models("co_co2")
        if ms:
            meta = ms[0]
            ctx.log(f"Dùng mô hình CO→CO2 mới nhất: {meta['id']}")
        else:
            ctx.log("Chưa có mô hình CO→CO2 → huấn luyện mới từ dữ liệu máy cầm tay")
            res = train_co_model(ctx, {"form": "loglin"})
            meta = R.get_meta(res["model_id"])
    return R.load_object(meta["id"]), meta


def co_to_co2(ctx, params: Dict[str, Any]) -> Dict[str, Any]:
    model, meta = _get_co_model(ctx, params.get("model_id"))
    ctx.progress(10, "Đọc dữ liệu trạm")
    d = load_station_hourly(params.get("source", "db"), params.get("stations") or None,
                            params.get("start"), params.get("end"))
    if d.empty:
        raise ValueError("Không có dữ liệu CO tại trạm trong khoảng đã chọn")
    sm = load_station_meta()
    d = d.merge(sm[["stationCode", "lat", "lon", "name"]], on="stationCode", how="left")
    n_noxy = d.loc[d["lat"].isna(), "stationCode"].nunique()
    if n_noxy:
        ctx.log(f"CẢNH BÁO: {n_noxy} trạm không có toạ độ → bỏ qua (bổ sung ở inputs/station_meta/)")
    d = d.dropna(subset=["lat", "lon"])
    reg = load_region(params.get("region"))
    if reg is not None:
        d = d[reg.contains(d["lon"].values, d["lat"].values)]
        ctx.log(f"Trong vùng '{reg.name}': {d['stationCode'].nunique()} trạm")
    if d.empty:
        raise ValueError("Không có trạm nào trong vùng đã chọn")
    unit = params.get("co_unit", "ugm3")
    if unit == "mgm3":
        d["CO"] = d["CO"] * 1000.0
    ctx.progress(30, "Kiểm soát chất lượng CO")
    if params.get("qc", True) and unit != "ppm":
        co_clean, qc_log = qc_station_co(d, params.get("exclude_stations", DEFAULT_EXCLUDE_STATIONS))
        qc_log.to_csv(ctx.out("qc_co_tram_thang.csv"), index=False, encoding="utf-8-sig")
        ctx.add_file("qc_co_tram_thang.csv", "Nhật ký kiểm soát chất lượng CO theo trạm-tháng")
        n0, n1 = int(d["CO"].notna().sum()), int(co_clean.notna().sum())
        ctx.log(f"QC CO: {n0} → {n1} bản ghi ({100 * (n0 - n1) / max(n0, 1):.1f}% bị loại)")
    else:
        co_clean = d["CO"].where(d["CO"] > 0)
    factor = 1.0 if unit == "ppm" else 1.0 / float(params.get("ugm3_per_ppm", 1145.0))
    d["CO_ppm"] = co_clean * factor
    d = d[d["CO_ppm"].notna()].copy()
    d["CO2_ppm"] = model.predict(d["CO_ppm"].values)
    d["ngoai_mien_hieu_chuan"] = d["CO_ppm"] > model.co_max
    period = params.get("period", "quarter")
    d["ky"] = period_label(d["time"], period)
    ctx.progress(70, "Tổng hợp theo trạm và kỳ")
    agg = d.groupby(["stationCode", "ky"]).agg(
        name=("name", "first"), lat=("lat", "first"), lon=("lon", "first"), n_gio=("CO2_ppm", "size"),
        CO_ppm_tb=("CO_ppm", "mean"), CO2_tb=("CO2_ppm", "mean"), CO2_trung_vi=("CO2_ppm", "median"),
        CO2_min=("CO2_ppm", "min"), CO2_max=("CO2_ppm", "max"),
        ty_le_ngoai_mien=("ngoai_mien_hieu_chuan", "mean")).reset_index()
    min_hours = int(params.get("min_hours", 1))
    agg = agg[agg["n_gio"] >= min_hours].round(4)
    if agg.empty:
        raise ValueError(f"Không có trạm-kỳ nào đủ {min_hours} giờ quan trắc CO hợp lệ")
    agg.to_csv(ctx.out("CO2_tram_theo_ky.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file("CO2_tram_theo_ky.csv", "CO2 trung bình theo trạm × kỳ (dùng cho bản đồ)")
    feats = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [float(r.lon), float(r.lat)]},
              "properties": {k: (None if pd.isna(v) else v) for k, v in r._asdict().items() if k not in ("Index",)}}
             for r in agg.itertuples()]
    with open(ctx.out("CO2_tram_theo_ky.geojson"), "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, ensure_ascii=False, default=str)
    ctx.add_file("CO2_tram_theo_ky.geojson", "Lớp điểm CO2 tại trạm (GeoJSON)")
    if params.get("export_hourly", False):
        h = d[["stationCode", "time", "CO", "CO_ppm", "CO2_ppm", "ngoai_mien_hieu_chuan"]].copy()
        h.to_csv(ctx.out("CO2_tram_theo_gio.csv"), index=False, encoding="utf-8-sig")
        ctx.add_file("CO2_tram_theo_gio.csv", "CO2 theo giờ tại từng trạm")
    share_out = float(d["ngoai_mien_hieu_chuan"].mean())
    if share_out > 0.05:
        ctx.log(f"LƯU Ý: {share_out:.1%} giờ có CO vượt miền hiệu chuẩn (> {model.co_max:g} ppm) – CO2 bị chặn")
    summ = agg.groupby("ky").agg(so_tram=("stationCode", "nunique"), CO2_tb=("CO2_tb", "mean"),
                                 CO2_min=("CO2_tb", "min"), CO2_max=("CO2_tb", "max")).reset_index().round(1)
    return {"model_id": meta["id"], "formula": meta.get("formula"), "n_hours": int(len(d)),
            "n_stations": int(agg["stationCode"].nunique()), "share_out_of_range": round(share_out, 4),
            "by_period": json.loads(summ.to_json(orient="records")), "period": period,
            "points_geojson": "CO2_tram_theo_ky.geojson"}


# ============================================================================
# B. XCO2 → CO2
# ============================================================================
def prepare_xco2(ctx, params: Dict[str, Any], region=None):
    """Đọc XCO2, lọc vùng, hiệu chỉnh độ lệch giữa vệ tinh và tính xu thế tăng nền."""
    bbox = list(region.bbox) if region is not None else params.get("bbox")
    x = load_xco2(params.get("sources"), params.get("origin", "csv"), bbox, params.get("xco2_start"), params.get("xco2_end"),
                  good_quality_only=bool(params.get("good_quality_only", False)))
    if region is not None:
        x = x[region.contains(x["longitude"].values, x["latitude"].values)]
    if len(x) < 5:
        raise ValueError(f"Chỉ có {len(x)} quan trắc XCO2 trong vùng/thời gian đã chọn")
    x = x.copy()
    x["decimal_year"] = x["year"] + (x["month"] - 1) / 12.0 + x["day"] / 365.0
    med = x.groupby("source")["xco2"].median()
    ref_src = params.get("reference_source") or ("OCO-2" if "OCO-2" in med.index else med.index[0])
    offset = (med - med[ref_src]).to_dict() if params.get("bias_correction", True) else {s: 0.0 for s in med.index}
    x["xco2_bc"] = x["xco2"] - x["source"].map(offset)
    slope = params.get("trend_slope")
    span = x["decimal_year"].max() - x["decimal_year"].min()
    if slope is None or slope == "":
        if span >= 1.0:
            slope, _ = np.polyfit(x["decimal_year"], x["xco2_bc"], 1)
        else:
            slope = 2.4
            ctx.log("Chuỗi XCO2 < 1 năm → dùng xu thế tăng nền mặc định 2,4 ppm/năm")
    slope = float(slope)
    ctx.log(f"XCO2: {len(x)} quan trắc {x['source'].value_counts().to_dict()}; độ lệch so với {ref_src}: "
            f"{ {k: round(v, 3) for k, v in offset.items()} }; xu thế {slope:.3f} ppm/năm")
    return x.reset_index(drop=True), {k: float(v) for k, v in offset.items()}, slope, ref_src


def pair_ground_xco2(gm: pd.DataFrame, x: pd.DataFrame, slope: float) -> pd.DataFrame:
    """Ghép mỗi điểm đo máy với quan trắc XCO2 gần nhất, ưu tiên cùng quý-năm (giống bai_bao2.pair_detail)."""
    xm, xy = x["month"].values, x["year"].values
    xlat, xlon = x["latitude"].values, x["longitude"].values
    xdy, xbc, xsrc = x["decimal_year"].values, x["xco2_bc"].values, x["source"].values
    xtime = x["time"].values
    circ = lambda a, b: np.minimum(np.abs(a - b), 12 - np.abs(a - b))  # noqa: E731
    rec = []
    for _, r in gm[gm["lat"].notna() & gm["lon"].notna()].iterrows():
        qn = (r["month"] - 1) // 3 + 1
        exact = (xy == r["datetime"].year) & np.isin(xm, [3 * qn - 2, 3 * qn - 1, 3 * qn])
        tier = -1
        if exact.any():
            idx = np.where(exact)[0]
        else:
            idx = np.array([], dtype=int)
            tier = 0
            while tier <= 6 and len(idx) == 0:
                idx = np.where(circ(xm, r["month"]) <= tier)[0]
                tier += 1
            tier -= 1
        if len(idx) == 0:
            continue
        dk = haversine_km(r["lat"], r["lon"], xlat[idx], xlon[idx])
        b = idx[np.argmin(dk)]
        rec.append({"STT": r["STT"], "lat": r["lat"], "lon": r["lon"], "co2_ground": r["co2"],
                    "T": r["T"], "RH": r["RH"], "WS": r["WS"],
                    "hour": r["datetime"].hour + r["datetime"].minute / 60,
                    "ngay_do": str(r["datetime"].date()), "match_distance_km": float(dk.min()),
                    "lech_thoi_gian_ngay": abs((pd.Timestamp(r["datetime"]) - pd.Timestamp(xtime[b])).days),
                    "nguon_ve_tinh": xsrc[b], "ghep_cung_quy": tier < 0, "xco2_obs_id": int(b),
                    "xco2_detrended": float(xbc[b] + slope * (r["decimal_year"] - xdy[b]))})
    return pd.DataFrame(rec)


def make_xco2_model(method: str, quick: bool = False):
    from .dl_models import MLPEnsemble, TorchEnsemble
    seeds = [0, 1] if quick else [0, 1, 2, 3, 4]
    epochs = 150 if quick else 400
    return {"RF": lambda: RandomForestRegressor(**RF_PARAMS), "LR": lambda: LinearRegression(),
            "MLP": lambda: MLPEnsemble(seeds), "ResMLP": lambda: TorchEnsemble("ResMLP", seeds, epochs=epochs),
            "FT": lambda: TorchEnsemble("FT", seeds, epochs=epochs),
            "DUMMY": lambda: DummyRegressor()}[method]


FEATURE_SETS = {"xco2": ["xco2_detrended"], "xco2_met": ["xco2_detrended", "T", "RH", "WS", "hour"]}


def train_xco2_model(ctx, params: Dict[str, Any]) -> Dict[str, Any]:
    region = load_region(params.get("region"))
    ctx.progress(5, "Chuẩn bị XCO2 và dữ liệu máy cầm tay")
    x, offset, slope, ref = prepare_xco2(ctx, params, region)
    gm = load_ground_mobile()
    if region is not None:
        gm = gm[region.contains(gm["lon"].values, gm["lat"].values)]
    pr = pair_ground_xco2(gm, x, slope)
    fs = params.get("features", "xco2")
    cols = FEATURE_SETS[fs]
    pr = pr.dropna(subset=cols + ["co2_ground"]).reset_index(drop=True)
    if len(pr) < 20:
        raise ValueError(f"Chỉ ghép được {len(pr)} cặp điểm đo – XCO2, cần ≥ 20")
    pr.to_csv(ctx.out("ghep_cap_diem_do_xco2.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file("ghep_cap_diem_do_xco2.csv", "Cặp điểm đo máy cầm tay – quan trắc XCO2")
    ctx.log(f"Ghép cặp: {len(pr)} điểm, {pr['xco2_obs_id'].nunique()} quan trắc XCO2, {pr['ngay_do'].nunique()} ngày đo, "
            f"khoảng cách TB {pr['match_distance_km'].mean():.1f} km")
    X = pr[cols].values.astype(float)
    y = pr["co2_ground"].values
    ul = pr[["lat", "lon"]].round(6).drop_duplicates()
    k = int(min(8, len(ul)))
    km = KMeans(n_clusters=k, n_init=10, random_state=42).fit(ul.values)
    lab = dict(zip(ul.astype(str).agg("_".join, axis=1), km.labels_))
    loc = pr[["lat", "lon"]].round(6).astype(str).agg("_".join, axis=1).map(lab)
    cvs = {"Ngẫu nhiên 10 phần": list(KFold(10, shuffle=True, random_state=42).split(X))}
    for nm, grp in (("Theo nhóm quan trắc vệ tinh", pr["xco2_obs_id"]), (f"Theo cụm không gian ({k} cụm)", loc),
                    ("Theo đợt đo (ngày)", pr["ngay_do"])):
        ng = grp.nunique()
        if ng >= 2:
            cvs[nm] = list(GroupKFold(min(5 if "cụm" not in nm else k, ng)).split(X, groups=grp))
    methods = params.get("methods") or ["RF", "ResMLP", "FT"]
    quick = bool(params.get("quick", False))
    rows, saved = [], []
    total = len(methods) * (len(cvs) + 1)
    step = 0
    best_cv = {}
    for mth in ["DUMMY"] + methods:
        for cvn, sp in cvs.items():
            if mth != "DUMMY":
                step += 1
                ctx.progress(10 + 80 * step / total, f"{mth} – {cvn}")
            p = np.zeros(len(y))
            for tr, te in sp:
                p[te] = make_xco2_model(mth, quick)().fit(X[tr], y[tr]).predict(X[te])
            rows.append({"Mô hình": mth, "Kiểm định": cvn, "n": len(y), "R2": round(r2_score(y, p), 3),
                         "RMSE (ppm)": round(mean_squared_error(y, p) ** 0.5, 1),
                         "MAE (ppm)": round(mean_absolute_error(y, p), 1)})
            if cvn.startswith("Theo cụm"):
                best_cv[mth] = p
            ctx.log(f"  {mth:7s} {cvn:30s} R2={rows[-1]['R2']:7.3f} RMSE={rows[-1]['RMSE (ppm)']:6.1f}")
        if mth == "DUMMY":
            continue
        step += 1
        ctx.progress(10 + 80 * step / total, f"Huấn luyện {mth} trên toàn bộ dữ liệu")
        m = make_xco2_model(mth, quick)().fit(X, y)
        key = R.make_key(task="xco2_co2", method=mth, features=fs, n=len(y), y=float(y.sum()), slope=round(slope, 4),
                         quick=quick, offset=offset)
        mid = R.new_model_dir("xco2_co2", mth, key)
        R.save_object(mid, m)
        mrows = {r["Kiểm định"]: r for r in rows if r["Mô hình"] == mth}
        R.save_meta(mid, {"task": "xco2_co2", "method": mth, "key": key, "features": cols, "feature_set": fs,
                          "offset": offset, "reference_source": ref, "trend_slope": slope,
                          "xco2_train_range": [float(pr["xco2_detrended"].min()), float(pr["xco2_detrended"].max())],
                          "co2_train_range": [float(y.min()), float(y.max())], "n_train": len(y),
                          "n_params": getattr(m, "n_params", None),
                          "metrics": {cv: {"R2": r["R2"], "RMSE": r["RMSE (ppm)"]} for cv, r in mrows.items()},
                          "region": region.describe() if region is not None else None, "source_job": ctx.id})
        saved.append(mid)
        ctx.log(f"  → đã lưu mô hình {mid}")
    T = pd.DataFrame(rows)
    T.to_csv(ctx.out("danh_gia_XCO2_CO2.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file("danh_gia_XCO2_CO2.csv", "Đánh giá mô hình XCO2→CO2 theo 4 cách kiểm định")
    piv = T.pivot_table(index="Mô hình", columns="Kiểm định", values="R2", sort=False)
    piv.to_csv(ctx.out("bang_R2.csv"), encoding="utf-8-sig")
    ctx.add_file("bang_R2.csv", "Bảng R² kiểm định (mô hình × cách kiểm định)")
    for mth, p in best_cv.items():
        if mth != "DUMMY":
            _scatter_png(ctx.out(f"quan_sat_du_doan_{mth}.png"), y, p, f"XCO2→CO2 {mth} – kiểm định theo cụm không gian")
            ctx.add_file(f"quan_sat_du_doan_{mth}.png", f"CO2 đo – dự đoán ({mth})")
    return {"models": saved, "table": json.loads(T.to_json(orient="records")), "n_pairs": len(pr),
            "offset": offset, "trend_slope": slope,
            "note": "R² ≈ 0 ở cấp điểm là giới hạn vật lý giữa nồng độ cột (XCO2) và nồng độ sát mặt đất – "
                    "đúng như kết luận của báo cáo; lớp XCO2 chủ yếu bổ sung thông tin phân bố cho bản đồ."}


def _get_xco2_model(ctx, params) -> Tuple[Any, Dict[str, Any]]:
    mid = params.get("model_id")
    if mid:
        meta = R.get_meta(mid)
        if not meta:
            raise FileNotFoundError(f"Không tìm thấy mô hình {mid}")
        return R.load_object(mid), meta
    method = params.get("method", "RF")
    ms = [m for m in R.list_models("xco2_co2") if m.get("method") == method and m.get("feature_set") == "xco2"]
    if ms:
        ctx.log(f"Dùng mô hình {method} đã huấn luyện: {ms[0]['id']}")
        return R.load_object(ms[0]["id"]), ms[0]
    ctx.log(f"Chưa có mô hình {method} → huấn luyện mới (vùng ghép cặp = toàn bộ điểm đo máy)")
    res = train_xco2_model(ctx, {**params, "methods": [method], "region": params.get("train_region"),
                                 "features": "xco2"})
    meta = R.get_meta(res["models"][0])
    return R.load_object(meta["id"]), meta


def xco2_to_co2(ctx, params: Dict[str, Any]) -> Dict[str, Any]:
    region = load_region(params.get("region"))
    model, meta = _get_xco2_model(ctx, params)
    ctx.progress(20, "Đọc XCO2 trong vùng")
    # dùng đúng độ lệch giữa vệ tinh & xu thế của mô hình (nếu có) để nhất quán với lúc huấn luyện
    x, offset, slope, ref = prepare_xco2(ctx, {**params, "trend_slope": params.get("trend_slope") or meta.get("trend_slope")},
                                         region)
    if meta.get("offset") and params.get("use_model_offset", True):
        x["xco2_bc"] = x["xco2"] - x["source"].map(lambda s: meta["offset"].get(s, offset.get(s, 0.0)))
    period = params.get("period", "quarter")
    x["ky"] = period_label(x["time"], period)
    if params.get("periods"):
        x = x[x["ky"].isin(params["periods"])]
        if x.empty:
            raise ValueError("Không có XCO2 trong các kỳ đã chọn")
    x["ref_decyear"] = x["ky"].map(lambda s: period_mid_decyear(s, period))
    x["xco2_detrended"] = x["xco2_bc"] + slope * (x["ref_decyear"] - x["decimal_year"])
    ctx.progress(50, f"Áp dụng mô hình {meta['method']}")
    x["co2_from_xco2"] = np.asarray(model.predict(x[["xco2_detrended"]].values), dtype=float)
    lo, hi = meta.get("xco2_train_range", [None, None])
    x["ngoai_khoang_huan_luyen"] = (x["xco2_detrended"] < lo) | (x["xco2_detrended"] > hi) if lo is not None else False
    grid = float(params.get("grid_deg", 0.05) or 0)
    if grid > 0:
        x["glon"] = np.floor(x["longitude"] / grid) * grid + grid / 2
        x["glat"] = np.floor(x["latitude"] / grid) * grid + grid / 2
        out = x.groupby(["ky", "glon", "glat"]).agg(
            xco2_tb=("xco2", "mean"), xco2_detrended=("xco2_detrended", "mean"),
            co2_from_xco2=("co2_from_xco2", "mean"), so_quan_trac=("xco2", "size"),
            nguon=("source", lambda s: ",".join(sorted(set(s)))),
            ngoai_khoang_huan_luyen=("ngoai_khoang_huan_luyen", "mean")).reset_index()
        out = out.rename(columns={"glon": "lon", "glat": "lat"})
    else:
        out = x.rename(columns={"longitude": "lon", "latitude": "lat"})[
            ["ky", "lon", "lat", "time", "source", "xco2", "xco2_detrended", "co2_from_xco2", "ngoai_khoang_huan_luyen"]]
    out = out.round(5)
    out.to_csv(ctx.out("CO2_tu_XCO2.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file("CO2_tu_XCO2.csv", "CO2 ước tính từ XCO2 (theo kỳ, " + (f"gộp lưới {grid}°" if grid else "từng quan trắc") + ")")
    feats = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [float(r["lon"]), float(r["lat"])]},
              "properties": {k: (None if (isinstance(v, float) and np.isnan(v)) else v)
                             for k, v in r.items() if k not in ("lon", "lat")}}
             for r in out.astype(object).to_dict("records")]
    with open(ctx.out("CO2_tu_XCO2.geojson"), "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, ensure_ascii=False, default=str)
    ctx.add_file("CO2_tu_XCO2.geojson", "Lớp điểm CO2 từ XCO2 (GeoJSON)")
    if region is not None:
        with open(ctx.out("vung.geojson"), "w", encoding="utf-8") as f:
            json.dump(region.to_geojson(), f)
        ctx.add_file("vung.geojson", "Ranh giới vùng đã dùng")
    share = float(x["ngoai_khoang_huan_luyen"].mean()) if lo is not None else 0.0
    if share > 0.2:
        ctx.log(f"LƯU Ý: {share:.0%} quan trắc XCO2 nằm ngoài khoảng huấn luyện "
                f"[{lo:.1f}, {hi:.1f}] ppm → nên dùng mô hình có đầu ra bị chặn (RF, ResMLP, FT-Transformer)")
    summ = out.groupby("ky").agg(so_diem=("co2_from_xco2", "size"), CO2_tb=("co2_from_xco2", "mean"),
                                 CO2_min=("co2_from_xco2", "min"), CO2_max=("co2_from_xco2", "max")).reset_index().round(1)
    return {"model_id": meta["id"], "method": meta["method"], "n_soundings": int(len(x)), "n_points": int(len(out)),
            "share_out_of_train_range": round(share, 3), "by_period": json.loads(summ.to_json(orient="records")),
            "period": period, "points_geojson": "CO2_tu_XCO2.geojson",
            "region": region.describe() if region is not None else None}
