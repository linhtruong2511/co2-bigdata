"""Phần thuần của `co2.ml.product` (không cần S3/Postgres)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest
import xarray as xr

from co2.ml import product
from co2.ml.idw import IDWParams


def month_ds(nlat=20, nlon=25, res=0.1):
    lat = 8.05 + res * np.arange(nlat)
    lon = 105.05 + res * np.arange(nlon)
    mean = np.full((nlat, nlon), np.nan, "f4")
    n_obs = np.zeros((nlat, nlon), "i4")
    unc = np.full((nlat, nlon), np.nan, "f4")
    # đường quỹ đạo: hai cột có quan trắc, XCO2 tăng theo vĩ độ
    for ix in (3, 20):
        mean[:, ix] = 410 + 0.1 * np.arange(nlat)
        n_obs[:, ix] = 5
        unc[:, ix] = 0.5
    return xr.Dataset(
        {
            "xco2_mean": (("lat", "lon"), mean),
            "xco2_unc_mean": (("lat", "lon"), unc),
            "n_obs": (("lat", "lon"), n_obs),
        },
        coords={"lat": lat, "lon": lon},
    )


def test_observed_cells_only_returns_cells_with_data():
    _lat, lon, val, unc = product.observed_cells(month_ds())
    assert len(val) == 40
    assert set(np.round(lon, 2)) == {105.35, 107.05}
    assert unc == pytest.approx(0.5)


def test_interpolate_fills_gaps_and_keeps_observed_values():
    ds = month_ds()
    mean, unc, n = product.interpolate_month(ds, IDWParams(max_distance_km=500))
    assert n == 40
    assert mean.dims == ("lat", "lon") and mean.dtype == np.float32
    assert np.isfinite(mean.values).all()  # 500 km phủ hết ô 2°×2,5°
    obs = ds["n_obs"].values > 0
    np.testing.assert_allclose(mean.values[obs], ds["xco2_mean"].values[obs], atol=1e-2)
    assert (unc.values >= 0).all()
    # Mặc định có số hạng khoảng cách: xa quỹ đạo → bất định cao hơn
    assert unc.values[:, 10].mean() > unc.values[:, 3].mean()


def test_interpolate_respects_max_distance():
    mean, unc, _ = product.interpolate_month(month_ds(), IDWParams(max_distance_km=20))
    assert np.isfinite(mean.values[:, 3]).all()
    assert np.isnan(mean.values[:, 12]).all() and np.isnan(unc.values[:, 12]).all()


def test_months_between_and_model_name():
    assert product.months_between(date(2025, 11, 20), date(2026, 2, 1)) == [
        (2025, 11),
        (2025, 12),
        (2026, 1),
        (2026, 2),
    ]
    with pytest.raises(ValueError):
        product.months_between(date(2026, 2, 1), date(2026, 1, 1))
    assert product.model_name_for("oco2") == "idw"
    assert product.model_name_for("gosat2") == "idw-gosat2"


def test_stats_are_json_safe():
    import json

    ds = month_ds()
    mean, unc, n = product.interpolate_month(ds, IDWParams(max_distance_km=20))
    stats = product._summary(mean, unc, n, IDWParams(max_distance_km=20), "oco2", None)
    json.dumps(stats, allow_nan=False)  # không NaN/Inf
    assert 0 < stats["coverage_fraction"] < 1
