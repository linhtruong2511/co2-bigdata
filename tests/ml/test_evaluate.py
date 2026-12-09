"""Kiểm định chéo theo khối không gian: hàm thuần."""

from __future__ import annotations

import numpy as np
import pytest

from co2.ml.evaluate import (
    block_cross_validate,
    block_folds,
    compute_metrics,
    cross_validate_months,
)
from co2.ml.idw import IDWParams


def smooth_field(n=600, seed=0, noise=0.2):
    rng = np.random.default_rng(seed)
    lat, lon = rng.uniform(8, 24, n), rng.uniform(102, 116, n)
    val = 410 + 0.3 * (lat - 8) + 0.1 * (lon - 102) + rng.normal(0, noise, n)
    return lat, lon, val


def test_same_block_same_fold_and_deterministic():
    lat, lon, _ = smooth_field()
    f1 = block_folds(lat, lon, block_deg=2.0, n_folds=5, seed=3)
    f2 = block_folds(lat, lon, block_deg=2.0, n_folds=5, seed=3)
    np.testing.assert_array_equal(f1, f2)
    keys = list(zip(np.floor(lat / 2), np.floor(lon / 2), strict=True))
    seen: dict = {}
    for k, f in zip(keys, f1, strict=True):
        assert seen.setdefault(k, f) == f  # mọi điểm cùng khối → cùng fold
    assert set(f1) == set(range(5))


def test_different_seed_changes_assignment():
    lat, lon, _ = smooth_field()
    a = block_folds(lat, lon, block_deg=2.0, n_folds=5, seed=0)
    b = block_folds(lat, lon, block_deg=2.0, n_folds=5, seed=1)
    assert (a != b).any()


def test_cv_idw_beats_mean_baseline_on_smooth_field():
    lat, lon, val = smooth_field()
    m = block_cross_validate(lat, lon, val, params=IDWParams(max_distance_km=800)).metrics()
    assert m.n > 500
    assert m.rmse < m.rmse_mean_baseline / 2
    assert m.r2 > 0.8
    assert abs(m.bias) < 0.5


def test_cv_covers_every_point_once():
    lat, lon, val = smooth_field(n=300)
    r = block_cross_validate(lat, lon, val, params=IDWParams(max_distance_km=2000))
    assert len(r.y_true) == 300
    assert sorted(r.y_true) == pytest.approx(sorted(val))


def test_points_too_far_are_counted_not_dropped_silently():
    lat, lon, val = smooth_field(n=100)
    m = block_cross_validate(lat, lon, val, params=IDWParams(max_distance_km=5)).metrics()
    assert m.n + m.n_no_prediction == 100
    assert m.n_no_prediction > 0


def test_compute_metrics_known_values():
    t = np.array([1.0, 2.0, 3.0, 4.0])
    p = np.array([1.5, 2.5, 3.5, np.nan])
    m = compute_metrics(t, p, np.array([1.0, 0.1, 1.0, 1.0]), np.full(4, 2.5))
    assert m.n == 3 and m.n_no_prediction == 1
    assert m.rmse == pytest.approx(0.5) and m.mae == pytest.approx(0.5)
    assert m.bias == pytest.approx(0.5)
    assert m.coverage_1sigma == pytest.approx(2 / 3)  # sai số 0,5: 1,0 và 1,0 phủ, 0,1 không


def test_all_nan_prediction_gives_nan_metrics():
    m = compute_metrics(np.ones(3), np.full(3, np.nan), np.ones(3), np.ones(3))
    assert m.n == 0 and np.isnan(m.rmse)
    assert m.as_dict()["rmse"] is None  # JSON-an toàn


def test_cross_validate_months_pools_errors():
    months = [(*smooth_field(200, seed=s)[:3], None) for s in (0, 1)]
    pooled, per = cross_validate_months(months, params=IDWParams(max_distance_km=800))
    assert len(per) == 2
    assert pooled.n == sum(p.n for p in per)


def test_bad_arguments():
    lat, lon, _ = smooth_field(10)
    with pytest.raises(ValueError):
        block_folds(lat, lon, block_deg=0, n_folds=5, seed=0)
    with pytest.raises(ValueError):
        block_folds(lat, lon, block_deg=2, n_folds=1, seed=0)
