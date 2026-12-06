"""M4.8 Writer: ghi lưới ngày vào Zarr và sounding vào GeoParquet **theo tháng** (qua ``storage``).

**Chỉ driver được gọi các hàm ghi ở đây** (worker trả dữ liệu về driver). Lý do: sounding gộp theo
tháng nên mỗi lần ghi một ngày là đọc-sửa-ghi cả tệp tháng; hai tiến trình cùng làm sẽ ghi đè
nhau. Zarr thì mỗi ngày một chunk nên an toàn hơn, nhưng vẫn theo quy ước một nơi ghi.

``Layout`` cho phép đổi gốc đường dẫn (mặc định ``processed/``) để test/benchmark ghi vào một
tiền tố tạm mà không đụng dữ liệu thật.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

import geopandas as gpd
import numpy as np
import pandas as pd

from co2 import domain
from co2.processing import gridding
from co2.processing.params import Params
from co2.storage import paths, zarr_io
from co2.storage.parquet_io import read_geoparquet, write_geoparquet
from co2.storage.s3 import get_filesystem

GRID_VARIABLES = {
    "xco2_mean": np.float32,
    "xco2_std": np.float32,
    "n_obs": np.int32,
    "xco2_unc_mean": np.float32,
}
_VAR_ATTRS = {
    "xco2_mean": {"units": "ppm", "long_name": "Mean XCO2 of QC-passed soundings"},
    "xco2_std": {"units": "ppm", "long_name": "Std of XCO2 within the cell (population, ddof=0)"},
    "xco2_unc_mean": {"units": "ppm", "long_name": "Mean XCO2 uncertainty"},
    "n_obs": {"long_name": "Number of soundings in the cell (0 = no data)"},
}


@dataclass(frozen=True)
class Layout:
    """Gốc đường dẫn vùng PROCESSED. Mặc định đúng quy ước của ``storage.paths``."""

    prefix: str = paths.PROCESSED

    def _rebase(self, path: str) -> str:
        return self.prefix + path[len(paths.PROCESSED) :]

    def grid_zarr(self, resolution_deg: float) -> str:
        return self._rebase(paths.grid_xco2_zarr(resolution_deg))

    def grid_monthly_zarr(self, resolution_deg: float) -> str:
        return self._rebase(paths.grid_xco2_monthly_zarr(resolution_deg))

    def soundings(self, source: str, year: int, month: int) -> str:
        return self._rebase(paths.soundings_parquet(source, year, month))


DEFAULT_LAYOUT = Layout()


def init_grid_store(
    params: Params,
    *,
    source: str = domain.OCO2_SOURCE,
    version: str = domain.OCO2_VERSION,
    layout: Layout = DEFAULT_LAYOUT,
) -> str:
    """Tạo (nếu chưa có) Zarr lưới ngày; đã có thì kiểm tra khớp lưới. Trả đường dẫn store.

    ``attrs`` ghi lưới và nguồn tại lúc tạo. Tham số QC *theo từng ngày* không nằm ở đây mà ở
    ``processing_runs.params_hash`` và cột ``params_hash`` của sounding.
    """
    path = layout.grid_zarr(params.res_deg)
    lat, lon = gridding.coords(params)
    zarr_io.create_grid_store(
        path,
        time=pd.date_range(domain.TIME_START, domain.TIME_END, freq="D"),
        lat=lat,
        lon=lon,
        variables=GRID_VARIABLES,
        attrs={
            "source": source,
            "product_version": version,
            "aoi_west_south_east_north": list(params.aoi),
            "resolution_deg": params.res_deg,
            "std_definition": "population (ddof=0)",
            "created_at": datetime.now(UTC).isoformat(),
        },
        var_attrs=_VAR_ATTRS,
    )
    return path


def write_grid_day(
    params: Params,
    day: date,
    grids: dict[str, np.ndarray],
    *,
    layout: Layout = DEFAULT_LAYOUT,
) -> None:
    """Ghi (hoặc ghi đè) đúng một ngày của Zarr lưới."""
    zarr_io.write_grid_day(layout.grid_zarr(params.res_deg), day, grids)


MONTHLY_VARIABLES = {**GRID_VARIABLES, "n_days": np.int32}
_MONTHLY_VAR_ATTRS = {
    **_VAR_ATTRS,
    "xco2_mean": {"units": "ppm", "long_name": "n_obs-weighted mean XCO2 over the month"},
    "xco2_std": {"units": "ppm", "long_name": "Std of XCO2 pooled over the month (ddof=0)"},
    "xco2_unc_mean": {"units": "ppm", "long_name": "n_obs-weighted mean XCO2 uncertainty"},
    "n_obs": {"long_name": "Total soundings in the cell over the month (0 = no data)"},
    "n_days": {"long_name": "Number of days with at least one sounding in the cell"},
}


def init_monthly_store(
    params: Params,
    *,
    source: str = domain.OCO2_SOURCE,
    version: str = domain.OCO2_VERSION,
    layout: Layout = DEFAULT_LAYOUT,
) -> str:
    """Tạo (nếu chưa có) Zarr lưới **tháng**; trục ``time`` là ngày đầu mỗi tháng. Trả đường dẫn.

    Cùng lưới ``lat/lon`` với lưới ngày. Mỗi tháng là một chunk nên ghi lại một tháng chỉ ghi đè
    đúng tháng đó (giống lưới ngày).
    """
    path = layout.grid_monthly_zarr(params.res_deg)
    lat, lon = gridding.coords(params)
    zarr_io.create_grid_store(
        path,
        time=pd.date_range(domain.TIME_START, domain.TIME_END, freq="MS"),
        lat=lat,
        lon=lon,
        variables=MONTHLY_VARIABLES,
        attrs={
            "source": source,
            "product_version": version,
            "aoi_west_south_east_north": list(params.aoi),
            "resolution_deg": params.res_deg,
            "aggregation": "n_obs-weighted mean and pooled std (ddof=0) of the daily grids",
            "created_at": datetime.now(UTC).isoformat(),
        },
        var_attrs=_MONTHLY_VAR_ATTRS,
    )
    return path


def write_grid_month(
    params: Params,
    year: int,
    month: int,
    grids: dict[str, np.ndarray],
    *,
    layout: Layout = DEFAULT_LAYOUT,
) -> None:
    """Ghi (hoặc ghi đè) đúng một tháng của Zarr lưới tháng."""
    zarr_io.write_grid_day(layout.grid_monthly_zarr(params.res_deg), date(year, month, 1), grids)


def _to_geodataframe(
    df: pd.DataFrame, *, source: str, version: str, day: date, params: Params
) -> gpd.GeoDataFrame:
    gdf = gpd.GeoDataFrame(
        df.drop(columns=["lat", "lon"]),
        geometry=gpd.points_from_xy(df["lon"], df["lat"]),
        crs="EPSG:4326",
    )
    gdf["source"] = source
    gdf["version"] = version
    gdf["file_day"] = day.isoformat()  # ngày của TỆP (có thể khác ngày UTC của sounding)
    gdf["params_hash"] = params.hash()
    return gdf


def write_soundings_day(
    df: pd.DataFrame,
    *,
    day: date,
    params: Params,
    source: str = domain.OCO2_SOURCE,
    version: str = domain.OCO2_VERSION,
    layout: Layout = DEFAULT_LAYOUT,
) -> int:
    """Ghi sounding đã QC của một ngày vào tệp **tháng** ``part-0``; trả về số dòng của ngày.

    Chạy lại một ngày: đọc tệp tháng, bỏ các dòng có ``file_day`` = ngày đó, thêm dòng mới, ghi lại
    (ghi đè nguyên tử trên S3) → idempotent, không ảnh hưởng ngày khác. Tháng của tệp tính theo
    **ngày của tệp** (không theo ``time``), nên sounding 23:59:59 của ngày D-1 trong tệp ngày D
    nằm ở tháng của D. ``df`` rỗng thì chỉ xóa phần của ngày đó (tệp tháng rỗng bị xóa hẳn).
    """
    path = layout.soundings(source, day.year, day.month)
    fs = get_filesystem()
    fs.invalidate_cache(path)

    parts = []
    removed = 0
    if fs.exists(path):
        old = read_geoparquet(path)
        keep = old["file_day"] != day.isoformat()
        removed = int((~keep).sum())
        if keep.any():
            parts.append(old[keep])
    if len(df):
        parts.append(_to_geodataframe(df, source=source, version=version, day=day, params=params))

    if not parts:
        if removed:  # tháng không còn dòng nào
            fs.rm(path)
        return 0
    out = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs="EPSG:4326")
    out = out.sort_values(["file_day", "time"], kind="stable").reset_index(drop=True)
    write_geoparquet(out, path)
    return len(df)
