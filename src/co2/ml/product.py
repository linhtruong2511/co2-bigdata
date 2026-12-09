"""Sinh bản đồ tháng XCO2 + độ bất định từ lưới tháng bằng IDW → COG → ``products`` (M5.6–M5.8).

Luồng một tháng: đọc lưới tháng ``processed/grid/.../xco2_monthly_<res>.zarr`` → lấy các ô có
quan trắc (``n_obs > 0``) → IDW trên toàn lưới → ghi hai COG (giá trị, độ bất định) → ghi hai dòng
``products``. Chạy lại cùng tháng ghi đè COG và cập nhật dòng ``products`` (idempotent; trạng thái
publish do M7 quản lý không bị đụng tới).

Quy ước tên (tạm, chưa chốt với người dùng, xem task_checklist mục B):

- ``model_name`` = ``idw`` cho OCO-2 (khớp đường dẫn COG hiện không có phần ``source``), nguồn khác
  là ``idw-<nguồn>`` để COG của hai nguồn không đè nhau.
- ``model_version`` = :data:`MODEL_VERSION`, tăng khi đổi **mã** nội suy. Tham số (``power``, ``k``...)
  nằm ở ``stats.params`` và tag COG, không nằm trong khóa.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date

import numpy as np
import xarray as xr
from shapely.geometry import box

from co2 import domain
from co2.ml.evaluate import Metrics, block_cross_validate
from co2.ml.idw import IDWInterpolator, IDWParams
from co2.storage import cog_io, paths, upsert_product, zarr_io

log = logging.getLogger(__name__)

MODEL_VERSION = "v1"
TYPE_MEAN = "xco2_monthly"
TYPE_UNC = "xco2_unc_monthly"
_VARS = ("xco2_mean", "xco2_unc_mean", "n_obs")
# Ngưỡng tối thiểu số ô quan trắc để sinh bản đồ tháng (~0,3% lưới 200×180); đặt theo các tháng OCO-2
# thật: tháng có 7–26 ô là tháng mới xử lý một vài ngày.
MIN_OBSERVED_CELLS = 100


def model_name_for(source: str) -> str:
    return "idw" if source == "oco2" else f"idw-{source}"


@dataclass
class MonthProduct:
    year: int
    month: int
    status: str  # "written" | "dry_run" | "no_data" | "too_sparse"
    n_observed_cells: int = 0
    n_predicted_cells: int = 0
    object_key: str | None = None
    unc_object_key: str | None = None
    cv: Metrics | None = None

    @property
    def label(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


def observed_cells(
    month: xr.Dataset,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Các ô có quan trắc của một tháng: ``(lat, lon, xco2_mean, xco2_unc_mean)`` mảng 1 chiều."""
    mean = month["xco2_mean"].values
    n_obs = month["n_obs"].values
    unc = month["xco2_unc_mean"].values
    has = (n_obs > 0) & np.isfinite(mean)
    iy, ix = np.nonzero(has)
    return (
        month["lat"].values[iy],
        month["lon"].values[ix],
        mean[iy, ix].astype("float64"),
        unc[iy, ix].astype("float64"),
    )


def interpolate_month(
    month: xr.Dataset, params: IDWParams
) -> tuple[xr.DataArray, xr.DataArray, int]:
    """IDW một tháng ra toàn lưới. Trả ``(giá trị, độ bất định, số ô quan trắc)``, float32 ``(lat, lon)``."""
    lat, lon, val, unc = observed_cells(month)
    model = IDWInterpolator(params).fit(lat, lon, val, unc)
    glat, glon = np.meshgrid(month["lat"].values, month["lon"].values, indexing="ij")
    pm, pu = model.predict(glat.ravel(), glon.ravel())
    coords = {"lat": month["lat"].values, "lon": month["lon"].values}
    shape = glat.shape
    mean = xr.DataArray(pm.reshape(shape).astype("float32"), dims=("lat", "lon"), coords=coords)
    uncert = xr.DataArray(pu.reshape(shape).astype("float32"), dims=("lat", "lon"), coords=coords)
    return mean, uncert, model.n_train


def _clean(x: float) -> float | None:
    """JSONB không nhận NaN/Inf."""
    return None if not math.isfinite(x) else round(float(x), 4)


def _summary(
    mean: xr.DataArray,
    unc: xr.DataArray,
    n_observed: int,
    params: IDWParams,
    source: str,
    cv: Metrics | None,
) -> dict:
    valid = np.isfinite(mean.values)
    stats: dict = {
        "source": source,
        "params": params.as_dict(),
        "n_observed_cells": n_observed,
        "n_predicted_cells": int(valid.sum()),
        "coverage_fraction": _clean(valid.mean()),
        "mean_ppm": _clean(np.nanmean(mean.values)) if valid.any() else None,
        "min_ppm": _clean(np.nanmin(mean.values)) if valid.any() else None,
        "max_ppm": _clean(np.nanmax(mean.values)) if valid.any() else None,
        "mean_unc_ppm": _clean(np.nanmean(unc.values)) if valid.any() else None,
    }
    if cv is not None:
        stats["cv_block"] = cv.as_dict()
    return stats


def build_month(
    year: int,
    month: int,
    *,
    source: str = "oco2",
    res_deg: float = domain.GRID_RES_DEG,
    params: IDWParams | None = None,
    cv: bool = False,
    block_deg: float = 2.0,
    dry_run: bool = False,
    min_cells: int = MIN_OBSERVED_CELLS,
    engine=None,
) -> MonthProduct:
    """Sinh sản phẩm một tháng.

    Tháng chưa có quan trắc nào → ``no_data``; có nhưng ít hơn ``min_cells`` ô → ``too_sparse``
    (bản đồ từ vài ô không có nghĩa, và sẽ bị publish nhầm); cả hai đều không ghi gì.
    """
    params = params or IDWParams()
    day0 = date(year, month, 1)
    grid_path = paths.grid_xco2_monthly_zarr(res_deg, source)
    if not zarr_io.store_exists(grid_path):
        raise FileNotFoundError(f"chưa có lưới tháng: {grid_path} (chạy co2.processing.monthly)")
    ds = zarr_io.open_grid(grid_path)
    try:
        times = ds.indexes["time"]
        t = np.datetime64(day0)
        if t not in times.values:
            return MonthProduct(year, month, "no_data")
        sel = ds[list(_VARS)].sel(time=t).load()
    finally:
        ds.close()

    n_cells = int(((sel["n_obs"].values > 0) & np.isfinite(sel["xco2_mean"].values)).sum())
    if n_cells == 0:
        return MonthProduct(year, month, "no_data")
    if n_cells < min_cells:
        log.warning("%04d-%02d: chỉ %d ô quan trắc (< %d), bỏ qua", year, month, n_cells, min_cells)
        return MonthProduct(year, month, "too_sparse", n_observed_cells=n_cells)

    mean, unc, n_obs_cells = interpolate_month(sel, params)
    metrics = None
    if cv:
        lat, lon, val, mu = observed_cells(sel)
        metrics = block_cross_validate(
            lat, lon, val, mu, params=params, block_deg=block_deg
        ).metrics()

    model = model_name_for(source)
    key_mean = paths.xco2_monthly_cog(year, month, model)
    key_unc = paths.xco2_unc_monthly_cog(year, month, model)
    result = MonthProduct(
        year,
        month,
        "dry_run" if dry_run else "written",
        n_observed_cells=n_obs_cells,
        n_predicted_cells=int(np.isfinite(mean.values).sum()),
        object_key=key_mean,
        unc_object_key=key_unc,
        cv=metrics,
    )
    if dry_run:
        return result

    tags = {
        "model_name": model,
        "model_version": MODEL_VERSION,
        "source": source,
        "month": f"{year:04d}-{month:02d}",
        "params": str(params.as_dict()),
        "units": "ppm",
    }
    cog_io.write_cog(key_mean, mean, tags={**tags, "variable": "xco2"})
    cog_io.write_cog(key_unc, unc, tags={**tags, "variable": "xco2_uncertainty"})

    stats = _summary(mean, unc, n_obs_cells, params, source, metrics)
    common = {
        "time": day0,
        "model_name": model,
        "model_version": MODEL_VERSION,
        "resolution_deg": res_deg,
        "bbox": box(*domain.AOI),
        "stats": stats,
        "engine": engine,
    }
    upsert_product(product_type=TYPE_MEAN, object_key=key_mean, **common)
    upsert_product(product_type=TYPE_UNC, object_key=key_unc, **common)
    log.info(
        "%s: %d ô quan trắc → %d ô dự đoán", result.label, n_obs_cells, result.n_predicted_cells
    )
    return result


def months_between(start: date, end: date) -> list[tuple[int, int]]:
    """Các tháng ``(năm, tháng)`` có giao với ``[start, end]``."""
    if end < start:
        raise ValueError(f"end ({end}) trước start ({start})")
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def run(start: date, end: date, **kwargs) -> list[MonthProduct]:
    """Sinh sản phẩm cho mọi tháng trong khoảng (theo thứ tự). Lỗi một tháng làm dừng cả lượt."""
    results: list[MonthProduct] = []
    for y, m in months_between(start, end):
        results.append(build_month(y, m, **kwargs))
    return results
