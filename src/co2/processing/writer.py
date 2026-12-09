"""M4.8 Writer: ghi lưới ngày vào Zarr và sounding vào GeoParquet **mỗi ngày một tệp** (qua
``storage``): ``soundings/source=…/year=…/month=…/part-YYYYMMDD.parquet``.

**Chỉ driver được gọi các hàm ghi ở đây** (worker trả dữ liệu về driver): theo quy ước một nơi ghi.
Mỗi ngày là một tệp Parquet riêng và một chunk Zarr riêng nên về kỹ thuật các ngày ghi độc lập, không
đọc-sửa-ghi; chuyển việc ghi sang worker là khả thi nhưng chưa làm.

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
from co2.storage.parquet_io import write_geoparquet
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

    def grid_zarr(self, resolution_deg: float, source: str = domain.OCO2_SOURCE) -> str:
        return self._rebase(paths.grid_xco2_zarr(resolution_deg, source=source))

    def grid_monthly_zarr(self, resolution_deg: float, source: str = domain.OCO2_SOURCE) -> str:
        return self._rebase(paths.grid_xco2_monthly_zarr(resolution_deg, source=source))

    def grid_aux_zarr(self, resolution_deg: float) -> str:
        """Zarr lưới phụ trợ (ERA5) theo ngày."""
        return self._rebase(paths.grid_aux_zarr(resolution_deg))

    def soundings(self, source: str, day: date) -> str:
        """Tệp sounding của một ngày."""
        return self._rebase(paths.soundings_parquet(source, day))

    def soundings_month(self, source: str, year: int, month: int) -> str:
        """Thư mục chứa các tệp ngày của một tháng."""
        return self._rebase(paths.soundings_month_dir(source, year, month))


DEFAULT_LAYOUT = Layout()


def init_grid_store(
    params: Params,
    *,
    source: str = domain.OCO2_SOURCE,
    version: str | None = domain.OCO2_VERSION,
    layout: Layout = DEFAULT_LAYOUT,
) -> str:
    """Tạo (nếu chưa có) Zarr lưới ngày; đã có thì kiểm tra khớp lưới. Trả đường dẫn store.

    ``attrs`` ghi lưới và nguồn tại lúc tạo (``version=None`` → ``product_version = "multi"``).
    Tham số QC *theo từng ngày* không nằm ở đây mà ở ``processing_runs.params_hash`` và cột
    ``params_hash`` của sounding.
    """
    path = layout.grid_zarr(params.res_deg, source=source)
    lat, lon = gridding.coords(params)
    zarr_io.create_grid_store(
        path,
        time=pd.date_range(domain.TIME_START, domain.TIME_END, freq="D"),
        lat=lat,
        lon=lon,
        variables=GRID_VARIABLES,
        attrs={
            "source": source,
            "product_version": version or "multi",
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
    source: str = domain.OCO2_SOURCE,
    layout: Layout = DEFAULT_LAYOUT,
) -> None:
    """Ghi (hoặc ghi đè) đúng một ngày của Zarr lưới."""
    zarr_io.write_grid_day(layout.grid_zarr(params.res_deg, source=source), day, grids)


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
    version: str | None = domain.OCO2_VERSION,
    layout: Layout = DEFAULT_LAYOUT,
) -> str:
    """Tạo (nếu chưa có) Zarr lưới **tháng**; trục ``time`` là ngày đầu mỗi tháng. Trả đường dẫn.

    Cùng lưới ``lat/lon`` với lưới ngày. Mỗi tháng là một chunk nên ghi lại một tháng chỉ ghi đè
    đúng tháng đó (giống lưới ngày). ``version=None`` → ``product_version = "multi"``.
    """
    path = layout.grid_monthly_zarr(params.res_deg, source=source)
    lat, lon = gridding.coords(params)
    zarr_io.create_grid_store(
        path,
        time=pd.date_range(domain.TIME_START, domain.TIME_END, freq="MS"),
        lat=lat,
        lon=lon,
        variables=MONTHLY_VARIABLES,
        attrs={
            "source": source,
            "product_version": version or "multi",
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
    source: str = domain.OCO2_SOURCE,
    layout: Layout = DEFAULT_LAYOUT,
) -> None:
    """Ghi (hoặc ghi đè) đúng một tháng của Zarr lưới tháng."""
    zarr_io.write_grid_day(
        layout.grid_monthly_zarr(params.res_deg, source=source), date(year, month, 1), grids
    )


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
    """Ghi sounding đã QC của một ngày vào **tệp riêng của ngày** ``part-YYYYMMDD.parquet`` (trong
    thư mục tháng của ``day``); trả về số dòng đã ghi.

    Ghi đè trọn tệp (nguyên tử trên S3) → chạy lại một ngày là idempotent và không đọc/động tới
    ngày khác. Tháng của tệp tính theo **ngày của tệp** (không theo ``time``), nên sounding
    23:59:59 của ngày D-1 trong tệp ngày D nằm ở tháng của D. ``df`` rỗng thì xóa tệp cũ của ngày
    đó (nếu có) và không tạo tệp rỗng.
    """
    path = layout.soundings(source, day)
    if not len(df):
        fs = get_filesystem()
        fs.invalidate_cache(path)
        if fs.exists(path):
            fs.rm(path)
        return 0
    gdf = _to_geodataframe(df, source=source, version=version, day=day, params=params)
    gdf = gdf.sort_values("time", kind="stable").reset_index(drop=True)
    write_geoparquet(gdf, path)
    return len(df)
