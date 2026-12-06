"""M1.3 Validator: mo thu tep, kiem tra bien bat buoc, dem sounding trong AOI."""
from __future__ import annotations

import hashlib
from pathlib import Path

import h5py
import numpy as np

from config import AOI


def sha256(path: Path, block: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(block):
            h.update(chunk)
    return h.hexdigest()


def inspect_h5(path: Path) -> None:
    """In cay bien cua tep (dung de chot var_map cho GOSAT-2)."""
    with h5py.File(path, "r") as f:
        def show(name, obj):
            if isinstance(obj, h5py.Dataset):
                print(f"{name}  {obj.shape} {obj.dtype}")
        f.visititems(show)


def validate_lite(path: Path, var_map: dict) -> dict:
    """Tra ve dict: status, reject_reason, n_total, n_aoi, n_aoi_good."""
    res = {"status": "REJECTED", "reject_reason": None}
    try:
        with h5py.File(path, "r") as f:
            missing = [v for v in var_map.values() if v not in f]
            if missing:
                res["reject_reason"] = f"thieu bien: {missing}"
                return res
            lat = f[var_map["latitude"]][:]
            lon = f[var_map["longitude"]][:]
            qf = f[var_map["xco2_quality_flag"]][:]
            xco2 = f[var_map["xco2"]][:]
    except Exception as e:  # tep hong / khong mo duoc
        res["reject_reason"] = f"khong mo duoc tep: {type(e).__name__}: {e}"
        return res

    w, s, e, n = AOI
    in_aoi = (lon >= w) & (lon <= e) & (lat >= s) & (lat <= n)
    good = in_aoi & (qf == 0) & np.isfinite(xco2)
    res.update(
        status="REGISTERED",
        n_total=int(lat.size),
        n_aoi=int(in_aoi.sum()),
        n_aoi_good=int(good.sum()),
        xco2_mean_aoi_good=float(xco2[good].mean()) if good.any() else None,
    )
    return res


def validate_station_csv(path: Path) -> dict:
    """M1.3 cho CSV trạm (tên tệp <mã trạm>_YYYYMMDD.csv): kiểm tra schema, thời gian, tính nhất
    quán với tên tệp. Giá trị không phải số hoặc trùng giờ chỉ được ghi nhận (không loại tệp);
    M1.4/M4 quyết định gắn qc_flag."""
    import pandas as pd
    from datetime import datetime

    from config import (STATION_META_COLS, STATION_MISSING_TOKENS, STATION_PARAMS,
                        STATION_REQUIRED_COLS, STATION_TIME_FORMAT)

    res = {"status": "REJECTED", "reject_reason": None}
    try:
        code, _, ds = path.stem.rpartition("_")
        day = datetime.strptime(ds, "%Y%m%d").date()
        df = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    except Exception as e:
        res["reject_reason"] = f"khong mo duoc tep: {type(e).__name__}: {e}"
        return res

    missing = [c for c in STATION_REQUIRED_COLS if c not in df.columns]
    if missing:
        res["reject_reason"] = f"thieu cot: {missing}"
        return res
    if df.empty:
        res["reject_reason"] = "tep khong co dong du lieu"
        return res

    t = pd.to_datetime(df["getTime"], format=STATION_TIME_FORMAT, errors="coerce")
    if t.isna().any():
        res["reject_reason"] = f"getTime khong hop le: {int(t.isna().sum())} dong"
        return res
    if not (df["stationCode"] == code).all():
        res["reject_reason"] = f"stationCode khac ten tep ({code})"
        return res
    if not (t.dt.date == day).all():
        res["reject_reason"] = f"co dong ngoai ngay {day}"
        return res

    params = [c for c in df.columns if c in STATION_PARAMS]
    if not params:
        res["reject_reason"] = "khong co cot chi tieu nao nhan dien duoc"
        return res
    unknown = [c for c in df.columns if c not in STATION_PARAMS and c not in STATION_META_COLS]

    non_numeric = n_values = 0
    for c in params:
        raw = df[c].str.strip()
        nonblank = ~raw.str.lower().isin(STATION_MISSING_TOKENS)  # token thiếu
        num = pd.to_numeric(raw.where(nonblank), errors="coerce")
        non_numeric += int((nonblank & num.isna()).sum())
        n_values += int(num.notna().sum())

    res.update(
        status="REGISTERED",
        n_rows=int(len(df)),
        params=params,
        unknown_columns=unknown,
        n_values=n_values,
        n_non_numeric=non_numeric,
        n_dup_time=int(t.duplicated().sum()),
        time_min=t.min().isoformat(),
        time_max=t.max().isoformat(),
    )
    return res


def validate_era5(path: Path, cfg: dict) -> dict:
    """M1.3 cho ERA5 (era5_sl_YYYYMMDD.nc): đủ biến, đủ 24 mốc giờ của đúng ngày, lưới phủ AOI,
    không biến nào toàn NaN. Giá trị ngoài khoảng hợp lý chỉ ghi cảnh báo."""
    import xarray as xr
    from datetime import datetime

    from config import AOI, ERA5_RANGES

    res = {"status": "REJECTED", "reject_reason": None}
    try:
        day = datetime.strptime(path.stem.rsplit("_", 1)[1], "%Y%m%d").date()
        ds = xr.open_dataset(path, engine="h5netcdf").load()
    except Exception as e:
        res["reject_reason"] = f"khong mo duoc tep: {type(e).__name__}: {e}"
        return res
    with ds:
        missing = [v for v in cfg["short_vars"] if v not in ds.data_vars]
        if missing:
            res["reject_reason"] = f"thieu bien: {missing}"
            return res
        tname = "valid_time" if "valid_time" in ds.coords else "time"
        times = ds[tname].values
        expected = np.array([np.datetime64(f"{day}T{h:02d}:00") for h in range(24)],
                            dtype=times.dtype)
        if times.size != 24 or not np.array_equal(np.sort(times), expected):
            res["reject_reason"] = f"khong du 24 moc gio cua ngay {day} (co {times.size})"
            return res
        lat = ds["latitude"].values if "latitude" in ds.coords else ds["lat"].values
        lon = ds["longitude"].values if "longitude" in ds.coords else ds["lon"].values
        w, s, e, n = AOI
        if lat.min() > s + 1e-6 or lat.max() < n - 1e-6 or lon.min() > w + 1e-6 or lon.max() < e - 1e-6:
            res["reject_reason"] = (f"luoi khong phu AOI: lat {lat.min()}..{lat.max()}, "
                                    f"lon {lon.min()}..{lon.max()}")
            return res

        stats, warnings = {}, []
        for v in cfg["short_vars"]:
            a = ds[v].values.astype("float64")
            fin = np.isfinite(a)
            if not fin.any():
                res["reject_reason"] = f"bien {v} toan NaN"
                return res
            lo, hi = float(a[fin].min()), float(a[fin].max())
            stats[v] = {"min": lo, "max": hi, "nan_frac": round(float(1 - fin.mean()), 6)}
            rng = ERA5_RANGES.get(v)
            if rng and (lo < rng[0] or hi > rng[1]):
                warnings.append(f"{v} ngoai khoang {rng}: {lo:.4g}..{hi:.4g}")
        res.update(status="REGISTERED", n_times=int(times.size), n_lat=int(lat.size),
                   n_lon=int(lon.size), vars=list(cfg["short_vars"]), stats=stats,
                   warnings=warnings)
    return res
