"""M4.8 Writer: Zarr lưới ngày (ghi theo vùng), GeoParquet sounding theo ngày."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import dask.array as da
import numpy as np
import pandas as pd
import xarray as xr

import gridding
from config import TIME_END, TIME_START, Params


def grid_store(out_root: Path, p: Params) -> Path:
    return out_root / "processed" / "grid" / f"xco2_daily_{p.res_label}deg.zarr"


def sounding_path(out_root: Path, source: str, day: date) -> Path:
    return (out_root / "processed" / "soundings" / f"source={source}"
            / f"year={day:%Y}" / f"month={day:%m}" / f"part-{day:%Y%m%d}.parquet")


def day_index(day: date) -> int:
    if not (TIME_START <= day <= TIME_END):
        raise ValueError(f"{day} nằm ngoài trục thời gian {TIME_START}..{TIME_END}")
    return (day - TIME_START).days


def trace_attrs(source: str, version: str, p: Params) -> dict:
    return {
        "source": source,
        "product_version": version,
        "aoi_west_south_east_north": list(p.aoi),
        "resolution_deg": p.res_deg,
        "qc": json.dumps({"require_flag0": p.require_flag0, "xco2_min": p.xco2_min,
                          "xco2_max": p.xco2_max}),
        "params_hash": p.hash(),
        "std_definition": "population (ddof=0)",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def aux_store(out_root: Path, p: Params) -> Path:
    return out_root / "processed" / "grid" / f"aux_daily_{p.res_label}deg.zarr"


def init_store(path: Path, p: Params, source: str, version: str, spec: dict,
               var_attrs: dict | None = None, extra_attrs: dict | None = None) -> Path:
    """Tạo store Zarr (chỉ metadata, chưa có chunk dữ liệu). Nếu đã có thì kiểm tra khớp lưới.

    spec: {tên biến: (giá trị nền, dtype)}; chunk (time=1, toàn bộ lat, lon).
    """
    lat, lon = gridding.coords(p)
    if path.exists():
        ds = xr.open_zarr(path, consolidated=False)
        try:
            if ds.attrs.get("source") != source:
                raise ValueError(f"{path} thuộc nguồn {ds.attrs.get('source')}, không phải {source}")
            if ds.sizes["lat"] != len(lat) or ds.sizes["lon"] != len(lon):
                raise ValueError(f"{path} khác kích thước lưới với tham số hiện tại")
        finally:
            ds.close()
        return path

    ndays = (TIME_END - TIME_START).days + 1
    time = pd.date_range(TIME_START, periods=ndays, freq="D")
    nlat, nlon = len(lat), len(lon)
    chunks = (1, nlat, nlon)
    ds = xr.Dataset(
        {name: (("time", "lat", "lon"), da.full((ndays, nlat, nlon), fill, dtype=dtype, chunks=chunks))
         for name, (fill, dtype) in spec.items()},
        coords={"time": time, "lat": lat, "lon": lon},
        attrs={**trace_attrs(source, version, p), **(extra_attrs or {})},
    )
    for name, attrs in (var_attrs or {}).items():
        ds[name].attrs.update(attrs)
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.to_zarr(path, mode="w", compute=False, consolidated=False)
    return path


def init_grid_store(out_root: Path, p: Params, source: str, version: str) -> Path:
    spec = {"xco2_mean": (np.nan, np.float32), "xco2_std": (np.nan, np.float32),
            "n_obs": (0, np.int32), "xco2_unc_mean": (np.nan, np.float32)}
    var_attrs = {
        "xco2_mean": {"units": "ppm", "long_name": "Mean XCO2 of QC-passed soundings"},
        "xco2_std": {"units": "ppm", "long_name": "Std of XCO2 within the cell"},
        "xco2_unc_mean": {"units": "ppm", "long_name": "Mean XCO2 uncertainty"},
        "n_obs": {"long_name": "Number of soundings in the cell (0 = no data)"},
    }
    return init_store(grid_store(out_root, p), p, source, version, spec, var_attrs)


def init_aux_store(out_root: Path, p: Params, version: str, overpass_hour_utc: int) -> Path:
    import aux_regrid
    spec = {v: (np.nan, np.float32) for v in aux_regrid.OUT_VARS}
    units = {"u10": "m s-1", "v10": "m s-1", "t2m": "K", "blh": "m", "sp": "Pa"}
    var_attrs = {}
    for v in aux_regrid.INSTANT:
        var_attrs[f"{v}_mean"] = {"units": units[v], "long_name": f"ERA5 {v}, daily mean (24 h UTC)"}
        var_attrs[f"{v}_op"] = {"units": units[v],
                                "long_name": f"ERA5 {v} at {overpass_hour_utc:02d}:00 UTC (satellite overpass)"}
    var_attrs["tp_sum"] = {"units": "m", "long_name": "ERA5 total precipitation, daily sum"}
    extra = {"overpass_hour_utc": overpass_hour_utc,
             "regrid_method": "bilinear (separable), 0.25 deg -> grid of resolution_deg"}
    return init_store(aux_store(out_root, p), p, "era5", version, spec, var_attrs, extra)


def write_grid_day(path: Path, day: date, grids: dict[str, np.ndarray]) -> None:
    """Ghi (hoặc ghi đè) đúng một ngày: chạy lại không ảnh hưởng ngày khác."""
    i = day_index(day)
    ds = xr.Dataset({k: (("time", "lat", "lon"), v[None]) for k, v in grids.items()})
    ds.to_zarr(path, region={"time": slice(i, i + 1)}, consolidated=False)


def write_soundings(df: pd.DataFrame, out_root: Path, source: str, version: str,
                    day: date, p: Params) -> Path | None:
    """GeoParquet một ngày một tệp; ghi đè nên idempotent. Ngày rỗng: xóa tệp cũ nếu có."""
    path = sounding_path(out_root, source, day)
    if len(df) == 0:
        path.unlink(missing_ok=True)
        return None
    import geopandas as gpd
    import pyarrow.parquet as pq

    gdf = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df["lon"], df["lat"]), crs="EPSG:4326")
    gdf = gdf.drop(columns=["lat", "lon"])
    gdf["source"], gdf["version"] = source, version
    path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(path, index=False, compression="zstd")

    table = pq.read_table(path)  # bổ sung metadata truy vết vào tệp
    meta = dict(table.schema.metadata or {})
    meta[b"co2_m4"] = json.dumps(trace_attrs(source, version, p)).encode()
    pq.write_table(table.replace_schema_metadata(meta), path, compression="zstd")
    return path


def write_monthly(out_root: Path, p: Params) -> Path:
    """Tổng hợp các lưới ngày thành lưới tháng (ghi lại toàn bộ store tháng, nhỏ)."""
    daily = xr.open_zarr(grid_store(out_root, p), consolidated=False)
    has_data = (daily["n_obs"] > 0).any(["lat", "lon"]).compute()
    d = daily.isel(time=has_data.values).load()
    parts = []
    for ym, g in d.groupby(d["time"].dt.strftime("%Y-%m")):
        a = gridding.aggregate(g)
        a["n_days_with_data"] = (g["n_obs"] > 0).any(["lat", "lon"]).sum()
        a = a.expand_dims(time=[pd.Timestamp(f"{ym}-01")])
        parts.append(a)
    path = grid_store(out_root, p).with_name(f"xco2_monthly_{p.res_label}deg.zarr")
    if not parts:
        raise ValueError("chưa có ngày nào có dữ liệu để tổng hợp tháng")
    out = xr.concat(parts, dim="time")
    out.attrs = dict(daily.attrs, aggregation="n_obs-weighted mean, pooled std, from daily grids")
    out.to_zarr(path, mode="w", consolidated=False)
    return path
