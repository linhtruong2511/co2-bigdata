"""
Khôi phục dữ liệu thiếu cho chuỗi quan trắc trạm theo giờ.

Chuyển từ missing_data_benchmark.py (đồng bộ với báo cáo tổng kết & bài GIS-IDEAS):
  - Thống kê : Mean, FFill, Rolling, Interp
  - Học máy  : KNN, MissForest, XGBoost
  - Đề xuất  : Meta-Ensemble Stacking (học trọng số trên mặt nạ HIỆU CHUẨN riêng, không rò rỉ)
  - Học sâu  : BRITS, SAITS (PyPOTS)
  - Đề xuất 2: Meta-Ensemble+SAITS
Hai chức năng:
  1. benchmark – che nhân tạo (MCAR / Block) trên dữ liệu thật rồi đánh giá MAE, RMSE, NMAE (như báo cáo)
  2. run       – điền các khoảng thiếu THẬT bằng phương pháp được chọn, xuất CSV đã khôi phục
Mô hình học sâu ở chức năng 2 được lưu vào kho mô hình và dùng lại ở lần sau (pretrained).
"""

# ruff: noqa: B023  # các hàm lồng (pred, add, dl) chỉ được gọi ĐỒNG BỘ trong đúng vòng lặp tạo ra chúng
import hashlib
import inspect
import json
import os
import time
import warnings
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.experimental import enable_iterative_imputer  # noqa: F401
from sklearn.impute import IterativeImputer, KNNImputer
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from . import model_registry as R
from .catalog import DL_METHODS as DL
from .catalog import IMPUTATION_ORDER as METHOD_ORDER
from .catalog import META1, META2, SCENARIOS, list_methods
from .datasources import POLLUTANTS, load_station_hourly
from .paths import model_dir

warnings.filterwarnings("ignore")

BLOCK_RATE = 0.10
MASK_SEED, CAL_SEED = 42, 4242
CORR_THRESHOLD = 0.6
N_STEPS, TRAIN_STRIDE = 48, 12


# ============================================================================
# 1. DỮ LIỆU
# ============================================================================
def qc_series(s: pd.Series, is_co: bool) -> pd.Series:
    s = s.copy()
    s[(s <= 0) | (s == -9999)] = np.nan
    if is_co:
        s[s > 15000] = np.nan
    if s.notna().any():
        s[s > s.quantile(0.995)] = np.nan
    grp = (s != s.shift()).cumsum()
    run = s.groupby(grp).transform("size")
    s[(run >= 6) & s.notna()] = np.nan  # cảm biến treo
    return s


def build_datasets(
    long: pd.DataFrame,
    mode: str,
    stations: list[str],
    variables: list[str],
    start: str | None,
    end: str | None,
    qc: bool = True,
) -> dict[str, pd.DataFrame]:
    """mode 'multi': mỗi trạm 1 bộ (các biến = chất ô nhiễm); 'co5': 1 bộ, các biến = CO tại nhiều trạm."""
    d = long[long["stationCode"].isin(stations)].copy()
    d["t"] = d["time"].dt.floor("h")
    t0 = pd.Timestamp(start) if start else d["t"].min()
    t1 = pd.Timestamp(end) if end else d["t"].max()
    idx = pd.date_range(t0.floor("h"), t1.floor("h"), freq="h")
    out: dict[str, pd.DataFrame] = {}
    if mode == "multi":
        for st in stations:
            g = d[d["stationCode"] == st].groupby("t")[variables].mean().reindex(idx)
            if qc:
                for c in variables:
                    g[c] = qc_series(g[c], c == "CO")
            g = g[[c for c in variables if g[c].notna().sum() >= 48]]
            if g.shape[1] >= 1:
                out[st] = g
    else:
        X = d.pivot_table(index="t", columns="stationCode", values="CO", aggfunc="mean")
        X = X.reindex(index=idx, columns=stations)
        if qc:
            for c in X.columns:
                X[c] = qc_series(X[c], True)
        X = X[[c for c in X.columns if X[c].notna().sum() >= 48]]
        if X.shape[1] >= 1:
            out["CO_" + str(X.shape[1]) + "_tram"] = X
    return out


def make_mask(obs: np.ndarray, kind: str, param: float, rng: np.random.Generator) -> np.ndarray:
    T, N = obs.shape
    m = np.zeros((T, N), dtype=bool)
    if kind == "mcar":
        return (rng.random((T, N)) < param) & obs
    L = int(param)
    for j in range(N):
        target, tries = int(BLOCK_RATE * obs[:, j].sum()), 0
        while (m[:, j] & obs[:, j]).sum() < target and tries < 200000:
            s = rng.integers(0, max(1, T - L))
            m[s : s + L, j] = True
            tries += 1
    return m & obs


# ============================================================================
# 2. PHƯƠNG PHÁP CƠ SỞ (giữ nguyên cài đặt của code GIS-IDEAS)
# ============================================================================
def impute_mean(df):
    return df.fillna(df.mean())


def impute_ffill(df):
    return df.ffill().bfill()


def impute_rolling(df):
    return df.fillna(df.rolling(6, min_periods=1).mean()).ffill().bfill()


def impute_interp(df):
    return df.interpolate(method="time", limit_direction="both")


def impute_knn(df):
    if df.shape[1] == 1:  # KNN cần >= 2 biến; 1 biến → nội suy thời gian
        return impute_interp(df)
    return pd.DataFrame(
        KNNImputer(n_neighbors=5).fit_transform(df), columns=df.columns, index=df.index
    )


def impute_missforest(df):
    if df.shape[1] == 1:
        return impute_interp(df)
    imp = IterativeImputer(
        estimator=RandomForestRegressor(n_estimators=100, n_jobs=-1, random_state=42),
        max_iter=10,
        random_state=42,
    )
    return pd.DataFrame(imp.fit_transform(df), columns=df.columns, index=df.index)


def feature_map_from(df):
    corr = df.corr()
    fmap = {}
    for t in df.columns:
        cs = corr[t].drop(t)
        sel = cs[cs.abs() >= CORR_THRESHOLD].index.tolist()
        if len(sel) < 2:
            sel = cs.abs().sort_values(ascending=False).head(3).index.tolist()
        fmap[t] = sel
    return fmap


def impute_xgb(df):
    import xgboost as xgb

    if df.shape[1] == 1:
        return impute_interp(df)
    fmap = feature_map_from(df)
    filled = df.fillna(df.mean())
    for col in df.columns:
        mcol = df[col].isnull()
        if mcol.sum() == 0:
            continue
        feats = fmap[col]
        train = filled.loc[~mcol, feats + [col]].dropna()
        test = filled.loc[mcol, feats]
        if len(train) < 20 or test.empty:
            continue
        model = xgb.XGBRegressor(n_estimators=100, max_depth=5, verbosity=0, random_state=42)
        model.fit(train[feats], train[col])
        filled.loc[mcol, col] = model.predict(test)
    return filled


BASE: dict[str, Callable[[pd.DataFrame], pd.DataFrame]] = {
    "Mean": impute_mean,
    "FFill": impute_ffill,
    "Rolling": impute_rolling,
    "Interp": impute_interp,
    "KNN": impute_knn,
    "MissForest": impute_missforest,
    "XGBoost": impute_xgb,
}


# ============================================================================
# 3. META-ENSEMBLE STACKING
# ============================================================================
def meta_fit(cal_preds: dict[str, np.ndarray], cal_true: np.ndarray) -> dict[str, Any]:
    """top-3 + luôn giữ Interp; Ridge(alpha=1) trên đầu ra chuẩn hoá; dự phòng trung bình trọng số 1/MAE."""
    names = list(cal_preds)
    P = np.column_stack([cal_preds[n] for n in names])
    ok = ~np.isnan(P).any(axis=1) & ~np.isnan(cal_true)
    err = np.array(
        [
            np.mean(np.abs(P[ok, i] - cal_true[ok])) if ok.any() else np.inf
            for i in range(len(names))
        ]
    )
    keep = set(np.argsort(err)[:3].tolist())
    if "Interp" in names:
        keep |= {names.index("Interp")}
    keep = sorted(keep)
    cfg: dict[str, Any] = {"names": [names[i] for i in keep], "err": err[keep], "mode": "fallback"}
    min_samples = max(20, int(0.005 * len(cal_true)))
    if ok.sum() >= max(min_samples, 10):
        sc = StandardScaler().fit(P[ok][:, keep])
        ridge = Ridge(alpha=1.0).fit(sc.transform(P[ok][:, keep]), cal_true[ok])
        cfg.update(mode="ridge", scaler=sc, ridge=ridge)
    return cfg


def meta_apply(cfg, preds, lo, hi):
    P = np.column_stack([preds[n] for n in cfg["names"]])
    if cfg["mode"] == "ridge":
        out = cfg["ridge"].predict(cfg["scaler"].transform(np.nan_to_num(P)))
    else:
        e = np.where(np.isfinite(cfg["err"]), cfg["err"], 1e9)
        w = 1 / (e + 1e-9)
        w /= w.sum()
        out = (np.nan_to_num(P) * w).sum(axis=1)
    return np.clip(out, lo, hi)


def describe_meta(cfg: dict[str, Any]) -> dict[str, Any]:
    d = {"mo_hinh_con": cfg["names"], "che_do": cfg["mode"]}
    if cfg["mode"] == "ridge":
        d["he_so_ridge"] = dict(
            zip(cfg["names"], np.round(cfg["ridge"].coef_ / cfg["scaler"].scale_, 4).tolist())
        )
    return d


# ============================================================================
# 4. HỌC SÂU (PyPOTS) – có lưu / nạp mô hình
# ============================================================================
def _build(cls, **kw):
    sig = inspect.signature(cls.__init__).parameters
    alias = {"d_ffn": "d_inner"}
    return cls(
        **{
            (k if k in sig else alias.get(k)): v
            for k, v in kw.items()
            if k in sig or alias.get(k) in sig
        }
    )


def _windows(Z, n, stride):
    T = Z.shape[0]
    if T < n:  # chuỗi ngắn hơn cửa sổ → đệm NaN
        Z = np.vstack([Z, np.full((n - T, Z.shape[1]), np.nan, dtype=Z.dtype)])
        T = n
    st = list(range(0, max(T - n, 0) + 1, stride))
    if st[-1] + n < T:
        st.append(T - n)
    return np.stack([Z[s : s + n] for s in st]), st


def _make_dl(name: str, n_features: int, epochs: int, device: str):
    from pypots.imputation import BRITS, SAITS

    common = dict(  # noqa: C408
        n_steps=N_STEPS,
        n_features=n_features,
        epochs=epochs,
        batch_size=64,
        patience=None,
        device=device,
    )
    if name == "BRITS":
        return _build(BRITS, rnn_hidden_size=64, **common)
    return _build(
        SAITS, n_layers=2, d_model=64, n_heads=4, d_k=16, d_v=16, d_ffn=128, dropout=0.1, **common
    )


def _pypots_save(model, path: str) -> None:
    if hasattr(model, "save"):
        model.save(path, overwrite=True)
    else:
        model.save_model(os.path.dirname(path), os.path.basename(path), overwrite=True)


def _pypots_load(model, path: str) -> None:
    if hasattr(model, "load"):
        model.load(path)
    else:
        model.load_model(path)


def impute_dl(
    name: str,
    df: pd.DataFrame,
    seed: int,
    epochs: int,
    device: str = "cpu",
    registry_key: str | None = None,
    retrain: bool = False,
    info: dict | None = None,
    log: Callable[[str], None] = print,
) -> pd.DataFrame:
    """Huấn luyện (hoặc nạp mô hình đã lưu nếu có registry_key) rồi điền giá trị thiếu."""
    import torch

    torch.manual_seed(seed)
    np.random.seed(seed)
    X = df.values.astype(float)
    T = X.shape[0]
    found = R.find("imputation", registry_key) if (registry_key and not retrain) else None
    if found:
        mu, sd = np.array(found["mu"]), np.array(found["sd"])
    else:
        mu, sd = np.nanmean(X, 0), np.nanstd(X, 0) + 1e-6
    Z = ((X - mu) / sd).astype("float32")
    model = _make_dl(name, Z.shape[1], epochs, device)
    if found:
        _pypots_load(model, R.model_path(found["id"], found["file"]))
        log(f"    {name}: dùng mô hình đã huấn luyện {found['id']}")
        if info is not None:
            info.setdefault("models_used", []).append(found["id"])
    else:
        t0 = time.time()
        Wtr, _ = _windows(Z, N_STEPS, TRAIN_STRIDE)
        model.fit({"X": Wtr})
        if registry_key:
            mid = R.new_model_dir("imputation", name, registry_key)
            fname = name.lower() + ".pypots"
            _pypots_save(model, R.model_path(mid, fname))
            n_par = (
                sum(p.numel() for p in model.model.parameters())
                if hasattr(model, "model")
                else None
            )
            R.save_meta(
                mid,
                {
                    "task": "imputation",
                    "method": name,
                    "key": registry_key,
                    "file": fname,
                    "mu": mu.tolist(),
                    "sd": sd.tolist(),
                    "variables": list(df.columns),
                    "n_steps": N_STEPS,
                    "epochs": epochs,
                    "seed": seed,
                    "n_params": n_par,
                    "train_rows": int(T),
                    "train_seconds": round(time.time() - t0, 1),
                    "period": [str(df.index.min()), str(df.index.max())],
                },
            )
            log(f"    {name}: đã huấn luyện và lưu mô hình {mid} ({time.time() - t0:.0f}s)")
            if info is not None:
                info.setdefault("models_trained", []).append(mid)
    Wte, st = _windows(Z, N_STEPS, N_STEPS // 2)
    res = model.predict({"X": Wte})
    P = res["imputation"] if isinstance(res, dict) else res
    Tp = max(T, N_STEPS)
    acc, cnt = np.zeros((Tp, Z.shape[1])), np.zeros((Tp, Z.shape[1]))
    for k, s in enumerate(st):
        acc[s : s + N_STEPS] += P[k]
        cnt[s : s + N_STEPS] += 1
    pred = (acc / np.maximum(cnt, 1))[:T]
    out = np.where(np.isnan(Z), pred, Z) * sd + mu
    return pd.DataFrame(out, index=df.index, columns=df.columns)


# ============================================================================
# 5. ĐÁNH GIÁ
# ============================================================================
def metrics(
    true: pd.DataFrame, pred: pd.DataFrame, m: np.ndarray, co_cols: list[str], sds
) -> dict[str, float]:
    nm, e_co = [], []
    for j, c in enumerate(true.columns):
        e = (pred.values[:, j] - true.values[:, j])[m[:, j]]
        e = e[~np.isnan(e)]
        if e.size == 0:
            continue
        nm.append(np.mean(np.abs(e)) / (sds[j] if sds[j] > 0 else 1))
        if c in co_cols:
            e_co.append(e)
    row = {"NMAE": float(np.mean(nm)) if nm else np.nan}
    if e_co:
        e = np.concatenate(e_co)
        row["MAE_CO"] = float(np.mean(np.abs(e)))
        row["RMSE_CO"] = float(np.sqrt(np.mean(e**2)))
    else:
        row["MAE_CO"] = row["RMSE_CO"] = np.nan
    return row


class PredCache:
    """Lưu dự đoán theo (dữ liệu, kịch bản, phương pháp, seed, tập) → lần chạy sau không tính lại."""

    def __init__(self, root: str, enabled: bool = True):
        self.root, self.enabled = root, enabled
        if enabled:
            os.makedirs(root, exist_ok=True)

    def _path(self, sig, sc, meth, seed, part):
        tag = f"{sig}__{sc}__{meth}__s{-1 if seed is None else int(seed)}__{part}"
        return os.path.join(
            self.root, tag.replace(" ", "").replace("%", "pct").replace("+", "plus") + ".npy"
        )

    def get(self, sig, sc, meth, seed, part, like, fn):
        p = self._path(sig, sc, meth, seed, part)
        if self.enabled and os.path.exists(p):
            A = np.load(p)
            if A.shape == like.shape:
                return pd.DataFrame(A.astype(float), index=like.index, columns=like.columns), True
        df = fn()
        if self.enabled:
            np.save(p, df.values.astype("float32"))
        return df, False


def data_signature(df: pd.DataFrame) -> str:
    h = hashlib.sha1()
    h.update(",".join(map(str, df.columns)).encode())
    h.update(str(df.index.min()).encode() + str(df.index.max()).encode())
    h.update(np.nan_to_num(df.values.astype("float32"), nan=-1e9).tobytes())
    return h.hexdigest()[:16]


def _resolve(params: dict[str, Any]):
    stations = params.get("stations") or []
    if not stations:
        raise ValueError("Chưa chọn trạm")
    variables = params.get("variables") or POLLUTANTS
    mode = params.get("mode", "multi")
    long = load_station_hourly(
        params.get("source", "db"), stations, params.get("start"), params.get("end")
    )
    if long.empty:
        raise ValueError("Không có dữ liệu trạm trong khoảng thời gian đã chọn")
    data = build_datasets(
        long,
        mode,
        stations,
        variables,
        params.get("start"),
        params.get("end"),
        qc=params.get("qc", True),
    )
    if not data:
        raise ValueError("Không đủ dữ liệu (mỗi biến cần ≥ 48 giờ có quan trắc)")
    return data, mode


def run_benchmark(ctx, params: dict[str, Any]) -> dict[str, Any]:
    """So sánh đồng bộ các phương pháp trên CÙNG dữ liệu, CÙNG mặt nạ thiếu."""
    data, mode = _resolve(params)
    want = [m for m in METHOD_ORDER if m in (params.get("methods") or METHOD_ORDER)]
    av = {m["id"]: m["available"] for m in list_methods()}
    skipped = [m for m in want if not av.get(m)]
    want = [m for m in want if av.get(m)]
    if skipped:
        ctx.log(f"Bỏ qua (thiếu thư viện): {', '.join(skipped)}")
    sc_names = params.get("scenarios") or [s[0] for s in SCENARIOS]
    scenarios = [s for s in SCENARIOS if s[0] in sc_names]
    epochs = int(params.get("epochs", 60))
    seeds = [int(s) for s in (params.get("seeds") or [0])]
    device = params.get("device", "cpu")
    use_cache = not params.get("retrain", False)
    cache = PredCache(os.path.join(model_dir(), "_imputation_pred_cache"), enabled=True)
    rows: list[dict[str, Any]] = []
    meta_info: dict[str, Any] = {}
    need_dl = any(m in want for m in DL + (META2,))
    total = len(data) * len(scenarios)
    step = 0

    for name, df in data.items():
        sig = data_signature(df) + f"-e{epochs}"
        obs = df.notna().values
        co_cols = [c for c in df.columns if c == "CO" or mode == "co5"]
        sds = df.std().values
        lo, hi = np.nanmin(df.values, 0), np.nanmax(df.values, 0)
        ctx.log(
            f"##### {name}: {df.shape[0]} giờ × {df.shape[1]} biến ({', '.join(df.columns)}), "
            f"có quan trắc {obs.mean():.1%}"
        )
        for sc_name, kind, param in scenarios:
            step += 1
            ctx.progress(100 * (step - 1) / total, f"{name} – {sc_name}")
            m = make_mask(obs, kind, param, np.random.default_rng(MASK_SEED))
            Xin = df.mask(m)
            mc = make_mask(Xin.notna().values, kind, param, np.random.default_rng(CAL_SEED))
            Xcal = Xin.mask(mc)

            def pred(meth, seed, part):
                X = Xin if part == "test" else Xcal
                if meth in BASE:
                    fn = lambda: BASE[meth](X)
                else:
                    fn = lambda: impute_dl(meth, X, seed, epochs, device, log=ctx.log)
                t = time.time()
                if not use_cache:
                    out = fn()
                    cache_hit = False
                    np.save(
                        cache._path(sig, sc_name, meth, seed, part), out.values.astype("float32")
                    )
                else:
                    out, cache_hit = cache.get(sig, sc_name, meth, seed, part, df, fn)
                return out, (0.0 if cache_hit else time.time() - t)

            def add(meth, seed, p, sec):
                r = {
                    "Bộ dữ liệu": name,
                    "Kịch bản": sc_name,
                    "Phương pháp": meth,
                    "seed": seed,
                    **metrics(df, p, m, co_cols, sds),
                    "giây": round(sec, 1),
                }
                rows.append(r)
                ctx.log(
                    f"    {meth:22s} MAE_CO={r['MAE_CO']:9.2f} RMSE_CO={r['RMSE_CO']:9.2f} "
                    f"NMAE={r['NMAE']:.3f}" + (f" seed={seed}" if seed is not None else "")
                )

            ctx.log(
                f"  === {sc_name}: kiểm tra {int(m.sum())} giá trị, hiệu chuẩn {int(mc.sum())} giá trị ==="
            )
            need_meta = META1 in want or META2 in want
            test_out, cal_out = {}, {}
            for b in BASE:
                if b in want or need_meta:
                    test_out[b], sec = pred(b, None, "test")
                    if b in want:
                        add(b, None, test_out[b], sec)
                    if need_meta:
                        cal_out[b], _ = pred(b, None, "cal")

            def run_meta(label, seed, t_out, c_out):
                t = time.time()
                meta = pd.DataFrame(index=df.index, columns=df.columns, dtype=float)
                kept = {}
                for j, c in enumerate(df.columns):
                    cfg = meta_fit(
                        {k: v[c].values[mc[:, j]] for k, v in c_out.items()}, df[c].values[mc[:, j]]
                    )
                    vals = meta_apply(cfg, {k: v[c].values for k, v in t_out.items()}, lo[j], hi[j])
                    meta[c] = np.where(Xin[c].isna(), vals, df[c].values)
                    kept[c] = describe_meta(cfg)
                add(label, seed, meta, time.time() - t)
                meta_info[
                    f"{name}|{sc_name}|{label}" + (f"|seed={seed}" if seed is not None else "")
                ] = kept

            if META1 in want:
                run_meta(META1, None, test_out, cal_out)
            if need_dl:
                for sd in seeds:
                    saits_t = saits_c = None
                    for dm in DL:
                        if dm in want or (dm == "SAITS" and META2 in want):
                            ctx.progress(
                                100 * (step - 1) / total, f"{name} – {sc_name} – {dm} seed {sd}"
                            )
                            p, sec = pred(dm, sd, "test")
                            if dm in want:
                                add(dm, sd, p, sec)
                            if dm == "SAITS":
                                saits_t = p
                    if META2 in want and saits_t is not None:
                        saits_c, _ = pred("SAITS", sd, "cal")
                        run_meta(
                            META2, sd, {**test_out, "SAITS": saits_t}, {**cal_out, "SAITS": saits_c}
                        )
            pd.DataFrame(rows).to_csv(ctx.out("chi_tiet.csv"), index=False, encoding="utf-8-sig")

    if not rows:
        raise RuntimeError("Không có kết quả nào (kiểm tra phương pháp/thư viện)")
    Rr = pd.DataFrame(rows)
    Rr.to_csv(ctx.out("chi_tiet.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file("chi_tiet.csv", "Chi tiết từng bộ dữ liệu × kịch bản × phương pháp")
    order = [s[0] for s in scenarios]
    meths = [m for m in METHOD_ORDER if m in Rr["Phương pháp"].unique()]
    per = (
        Rr.groupby(["Bộ dữ liệu", "Kịch bản", "Phương pháp"])[["MAE_CO", "RMSE_CO", "NMAE"]]
        .mean()
        .reset_index()
    )
    tables = {}
    for metric in ("MAE_CO", "RMSE_CO", "NMAE"):
        tab = (
            per.groupby(["Kịch bản", "Phương pháp"])[metric].mean().unstack().reindex(order)[meths]
        )
        tab.loc["Trung bình"] = tab.mean()
        rk = per.assign(rank=per.groupby(["Bộ dữ liệu", "Kịch bản"])[metric].rank())
        tab.loc["Hạng trung bình"] = rk.groupby("Phương pháp")["rank"].mean().reindex(meths)
        tab = tab.round(3 if metric == "NMAE" else 1)
        fname = f"bang_{metric}.csv"
        tab.to_csv(ctx.out(fname), encoding="utf-8-sig")
        unit = "không thứ nguyên" if metric == "NMAE" else "µg/m³"
        ctx.add_file(fname, f"Bảng {metric} ({unit})")
        tables[metric] = json.loads(
            tab.reset_index().rename(columns={"index": "Kịch bản"}).to_json(orient="records")
        )
    with open(ctx.out("meta_ensemble_cau_hinh.json"), "w", encoding="utf-8") as f:
        json.dump(meta_info, f, ensure_ascii=False, indent=1)
    ctx.add_file(
        "meta_ensemble_cau_hinh.json", "Cấu hình Meta-Ensemble đã học (mô hình con, hệ số Ridge)"
    )
    avg = tables["MAE_CO"][-2]
    best = min(
        (k for k in avg if k != "Kịch bản" and avg[k] is not None),
        key=lambda k: avg[k],
        default=None,
    )
    return {
        "tables": tables,
        "methods": meths,
        "scenarios": order,
        "datasets": list(data.keys()),
        "best_method_MAE_CO": best,
        "skipped_methods": skipped,
    }


# ============================================================================
# 6. KHÔI PHỤC THẬT (vận hành)
# ============================================================================
def _gap_lengths(isna: np.ndarray) -> np.ndarray:
    """Độ dài khoảng thiếu (giờ) mà mỗi ô thuộc về; 0 nếu có quan trắc."""
    out = np.zeros(len(isna), dtype=int)
    i = 0
    n = len(isna)
    while i < n:
        if isna[i]:
            j = i
            while j < n and isna[j]:
                j += 1
            out[i:j] = j - i
            i = j
        else:
            i += 1
    return out


def run_impute(ctx, params: dict[str, Any]) -> dict[str, Any]:
    data, mode = _resolve(params)
    method = params.get("method", META2)
    av = {m["id"]: m for m in list_methods()}
    if method not in av:
        raise ValueError(f"Phương pháp không hợp lệ: {method}")
    if not av[method]["available"]:
        raise RuntimeError(f"Thiếu thư viện cho {method}: {', '.join(av[method]['missing'])}")
    epochs = int(params.get("epochs", 60))
    seed = int(params.get("seed", 0))
    device = params.get("device", "cpu")
    retrain = bool(params.get("retrain", False))
    max_gap = int(params.get("max_gap_hours", 72) or 0)
    info: dict[str, Any] = {}
    long_rows, summary = [], []
    n = len(data)
    for k, (name, df) in enumerate(data.items()):
        ctx.progress(100 * k / n, f"Khôi phục {name} bằng {method}")
        sig = data_signature(df)
        lo, hi = np.nanmin(df.values, 0), np.nanmax(df.values, 0)

        def dl(meth: str, X: pd.DataFrame, part: str) -> pd.DataFrame:
            key = R.make_key(
                task="imputation",
                method=meth,
                data=sig,
                part=part,
                epochs=epochs,
                seed=seed,
                n_steps=N_STEPS,
                variables=list(df.columns),
            )
            return impute_dl(
                meth,
                X,
                seed,
                epochs,
                device,
                registry_key=key,
                retrain=retrain,
                info=info,
                log=ctx.log,
            )

        if method in BASE:
            filled = BASE[method](df)
        elif method in DL:
            filled = dl(method, df, "full")
        else:
            obs = df.notna().values
            mc = make_mask(obs, "mcar", 0.10, np.random.default_rng(CAL_SEED))
            Xcal = df.mask(mc)
            t_out = {b: f(df) for b, f in BASE.items()}
            c_out = {b: f(Xcal) for b, f in BASE.items()}
            if method == META2:
                t_out["SAITS"] = dl("SAITS", df, "full")
                c_out["SAITS"] = dl("SAITS", Xcal, "cal")
            filled = pd.DataFrame(index=df.index, columns=df.columns, dtype=float)
            cfgs = {}
            for j, c in enumerate(df.columns):
                cfg = meta_fit(
                    {b: v[c].values[mc[:, j]] for b, v in c_out.items()}, df[c].values[mc[:, j]]
                )
                filled[c] = np.where(
                    df[c].isna(),
                    meta_apply(cfg, {b: v[c].values for b, v in t_out.items()}, lo[j], hi[j]),
                    df[c].values,
                )
                cfgs[c] = describe_meta(cfg)
            info.setdefault("meta_config", {})[name] = cfgs

        for j, c in enumerate(df.columns):
            orig = df[c].values
            isna = np.isnan(orig)
            gl = _gap_lengths(isna)
            new = filled[c].values.astype(float)
            too_long = isna & (gl > max_gap) if max_gap > 0 else np.zeros_like(isna)
            new = np.where(too_long, np.nan, new)
            station = name if mode == "multi" else c
            var = c if mode == "multi" else "CO"
            long_rows.append(
                pd.DataFrame(
                    {
                        "stationCode": station,
                        "time": df.index,
                        "bien": var,
                        "gia_tri_goc": orig,
                        "gia_tri_khoi_phuc": new,
                        "da_khoi_phuc": isna & ~np.isnan(new),
                        "do_dai_khoang_thieu_gio": gl,
                    }
                )
            )
            summary.append(
                {
                    "Trạm": station,
                    "Biến": var,
                    "Số giờ": len(orig),
                    "Có quan trắc": int((~isna).sum()),
                    "Thiếu": int(isna.sum()),
                    "Đã khôi phục": int((isna & ~np.isnan(new)).sum()),
                    "Bỏ qua (khoảng > ngưỡng)": int(too_long.sum()),
                    "Tỷ lệ có dữ liệu sau (%)": round(
                        100 * (~np.isnan(np.where(isna, new, orig))).mean(), 1
                    ),
                }
            )
    ctx.progress(95, "Ghi kết quả")
    out = pd.concat(long_rows, ignore_index=True)
    out["time"] = pd.to_datetime(out["time"]).dt.strftime("%Y-%m-%d %H:%M:%S")
    out.to_csv(ctx.out("du_lieu_khoi_phuc_dang_dai.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file(
        "du_lieu_khoi_phuc_dang_dai.csv", "Dữ liệu sau khôi phục (dạng dài, có cờ đánh dấu)"
    )
    wide = out.pivot_table(
        index=["stationCode", "time"], columns="bien", values="gia_tri_khoi_phuc"
    ).reset_index()
    wide = wide.rename(columns={"time": "getTime"})
    wide.to_csv(ctx.out("du_lieu_khoi_phuc_TEDP.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file(
        "du_lieu_khoi_phuc_TEDP.csv",
        "Dữ liệu sau khôi phục (định dạng TEDP – dùng cho bước CO→CO2)",
    )
    S = pd.DataFrame(summary)
    S.to_csv(ctx.out("tom_tat.csv"), index=False, encoding="utf-8-sig")
    ctx.add_file("tom_tat.csv", "Tóm tắt số giá trị đã khôi phục")
    with open(ctx.out("thong_tin.json"), "w", encoding="utf-8") as f:
        json.dump(
            {"method": method, "params": params, **info},
            f,
            ensure_ascii=False,
            indent=1,
            default=str,
        )
    ctx.add_file("thong_tin.json", "Thông tin chạy & mô hình đã dùng")
    return {
        "method": method,
        "summary": json.loads(S.to_json(orient="records")),
        "models_trained": info.get("models_trained", []),
        "models_used": info.get("models_used", []),
        "output_for_next_step": "du_lieu_khoi_phuc_TEDP.csv",
    }
