"""IDW: hàm thuần, không cần S3/Postgres."""

from __future__ import annotations

import numpy as np
import pytest

from co2.ml import idw
from co2.ml.idw import IDWInterpolator, IDWParams


def test_exact_at_observation_points():
    lat, lon = np.array([10.0, 12.0, 14.0]), np.array([105.0, 106.0, 107.0])
    val = np.array([410.0, 412.0, 415.0])
    m = IDWInterpolator(IDWParams(k=3)).fit(lat, lon, val)
    mean, _ = m.predict(lat, lon)
    np.testing.assert_allclose(mean, val, atol=1e-3)


def test_midpoint_of_two_points_is_average():
    m = IDWInterpolator(IDWParams(k=2, max_distance_km=1000)).fit(
        np.array([10.0, 10.0]), np.array([105.0, 106.0]), np.array([410.0, 414.0])
    )
    mean, _ = m.predict(np.array([10.0]), np.array([105.5]))
    assert mean[0] == pytest.approx(412.0, abs=1e-6)


def test_constant_field_gives_constant_and_only_measurement_error():
    rng = np.random.default_rng(0)
    lat, lon = rng.uniform(8, 12, 30), rng.uniform(104, 108, 30)
    m = IDWInterpolator(IDWParams(distance_unc_ppm_per_km=0.0)).fit(
        lat, lon, np.full(30, 411.0), np.full(30, 0.4)
    )
    mean, unc = m.predict(np.array([10.0]), np.array([106.0]))
    assert mean[0] == pytest.approx(411.0)
    # Không có độ phân tán; sai số đo của trung bình có trọng số ≤ 0,4 (và > 0)
    assert 0 < unc[0] <= 0.4 + 1e-9


def test_uncertainty_grows_with_neighbour_disagreement():
    lat = np.array([10.0, 10.0, 10.0, 10.0])
    lon = np.array([105.0, 105.1, 105.2, 105.3])
    calm = IDWInterpolator().fit(lat, lon, np.array([410.0, 410.1, 409.9, 410.0]))
    wild = IDWInterpolator().fit(lat, lon, np.array([405.0, 415.0, 404.0, 416.0]))
    _, u_calm = calm.predict(np.array([10.0]), np.array([105.15]))
    _, u_wild = wild.predict(np.array([10.0]), np.array([105.15]))
    assert u_wild[0] > 10 * u_calm[0]


def test_distance_term_raises_uncertainty_far_from_data():
    args = (np.array([10.0, 10.0]), np.array([105.0, 105.2]), np.array([410.0, 410.0]))
    near_p, far_p = np.array([10.0]), np.array([105.1])
    base = IDWInterpolator(IDWParams(distance_unc_ppm_per_km=0.0)).fit(*args)
    with_d = IDWInterpolator(IDWParams(distance_unc_ppm_per_km=0.01)).fit(*args)
    _, u0 = base.predict(near_p, far_p)
    _, u1 = with_d.predict(near_p, far_p)
    d_km = 0.1 * idw.KM_PER_DEG_LON_EQ * np.cos(np.radians(10.0))
    assert u1[0] == pytest.approx(np.hypot(u0[0], 0.01 * d_km), rel=1e-3)


def test_beyond_max_distance_is_nan():
    m = IDWInterpolator(IDWParams(max_distance_km=50)).fit(
        np.array([10.0]), np.array([105.0]), np.array([410.0])
    )
    mean, unc = m.predict(np.array([10.0, 20.0]), np.array([105.0, 105.0]))
    assert mean[0] == pytest.approx(410.0, abs=1e-3)
    assert np.isnan(mean[1]) and np.isnan(unc[1])


def test_neighbours_outside_radius_do_not_contribute():
    # điểm A cách ~11 km, điểm B cách ~222 km; bán kính 100 km → chỉ A có trọng số
    m = IDWInterpolator(IDWParams(k=2, max_distance_km=100)).fit(
        np.array([10.1, 12.0]), np.array([105.0, 105.0]), np.array([410.0, 430.0])
    )
    mean, _ = m.predict(np.array([10.0]), np.array([105.0]))
    assert mean[0] == pytest.approx(410.0)


def test_single_neighbour_uses_global_spread_fallback():
    # tập huấn luyện có độ lệch chuẩn ~5; điểm dự đoán chỉ có 1 láng giềng trong bán kính
    lat = np.array([10.0, 20.0, 20.1])
    lon = np.array([105.0, 105.0, 105.0])
    m = IDWInterpolator(IDWParams(k=3, max_distance_km=100, distance_unc_ppm_per_km=0.0)).fit(
        lat, lon, np.array([410.0, 420.0, 400.0])
    )
    _, unc = m.predict(np.array([10.2]), np.array([105.0]))
    assert unc[0] == pytest.approx(np.array([410.0, 420.0, 400.0]).std(), rel=1e-6)


def test_nan_inputs_are_dropped():
    m = IDWInterpolator().fit(
        np.array([10.0, 11.0, np.nan]),
        np.array([105.0, 106.0, 107.0]),
        np.array([410.0, np.nan, 412.0]),
    )
    assert m.n_train == 1


def test_chunking_does_not_change_result(monkeypatch):
    rng = np.random.default_rng(1)
    lat, lon = rng.uniform(8, 12, 200), rng.uniform(104, 108, 200)
    val = 410 + rng.normal(0, 1, 200)
    tlat, tlon = rng.uniform(8, 12, 300), rng.uniform(104, 108, 300)
    full = IDWInterpolator().fit(lat, lon, val).predict(tlat, tlon)
    monkeypatch.setattr(idw, "_CHUNK_ELEMS", 1000)  # → ~5 điểm mỗi lượt
    small = IDWInterpolator().fit(lat, lon, val).predict(tlat, tlon)
    np.testing.assert_allclose(full[0], small[0])
    np.testing.assert_allclose(full[1], small[1])


def test_k_larger_than_training_size_is_ok():
    m = IDWInterpolator(IDWParams(k=50)).fit(
        np.array([10.0, 11.0]), np.array([105.0, 105.0]), np.array([410.0, 412.0])
    )
    mean, _ = m.predict(np.array([10.5]), np.array([105.0]))
    assert mean[0] == pytest.approx(411.0, abs=1e-3)


def test_errors():
    with pytest.raises(RuntimeError):
        IDWInterpolator().predict(np.array([1.0]), np.array([1.0]))
    with pytest.raises(ValueError, match="không có điểm"):
        IDWInterpolator().fit(np.array([np.nan]), np.array([1.0]), np.array([1.0]))
    with pytest.raises(ValueError, match="cùng"):
        IDWInterpolator().fit(np.array([1.0, 2.0]), np.array([1.0]), np.array([1.0]))
    for bad in ({"power": 0}, {"k": 0}, {"max_distance_km": 0}, {"distance_unc_ppm_per_km": -1}):
        with pytest.raises(ValueError):
            IDWParams(**bad)
