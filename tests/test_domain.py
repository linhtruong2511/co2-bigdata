from datetime import date

import pytest

from co2 import domain


def test_default_grid_shape():
    assert domain.grid_shape() == (200, 180)


def test_aoi_divisible_by_default_resolution():
    # Không ném lỗi nghĩa là AOI chia hết cho GRID_RES_DEG
    domain.grid_shape(domain.AOI, domain.GRID_RES_DEG)


@pytest.mark.parametrize("res", [0.25, 0.5, 1.0])
def test_grid_shape_other_resolutions(res):
    w, s, e, n = domain.AOI
    assert domain.grid_shape(res_deg=res) == (round((n - s) / res), round((e - w) / res))


@pytest.mark.parametrize(
    ("aoi", "res"),
    [
        (domain.AOI, 0.7),  # không chia hết
        (domain.AOI, 0),
        (domain.AOI, -0.1),
        ((118.0, 5.0, 100.0, 25.0), 0.1),  # west > east
        ((100.0, 25.0, 118.0, 5.0), 0.1),  # south > north
    ],
)
def test_grid_shape_rejects_invalid(aoi, res):
    with pytest.raises(ValueError):
        domain.grid_shape(aoi, res)


def test_aoi_covers_vietnam():
    w, s, e, n = domain.AOI
    # đất liền Việt Nam ~ lon 102–110, lat 8–24 (cộng vùng đệm)
    assert w <= 102 and e >= 110 and s <= 8 and n >= 24


def test_time_axis_ordered_and_covers_oco2_start():
    assert domain.TIME_START < domain.TIME_END
    assert domain.TIME_START == date(2014, 9, 1)  # OCO-2 bắt đầu có dữ liệu từ 09/2014


def test_lite_vars_are_the_six_required():
    assert set(domain.LITE_VARS) == {
        "xco2",
        "xco2_uncertainty",
        "xco2_quality_flag",
        "latitude",
        "longitude",
        "time",
    }


def test_oco2_day_from_name():
    from datetime import date

    from co2.domain import oco2_day_from_name

    assert oco2_day_from_name("oco2_LtCO2_260101_B11300Ar_260529211516s.nc4") == date(2026, 1, 1)
    for bad in (
        "foo.nc4",
        "oco2_LtCO2_261301_x.nc4",
        "oco3_LtCO2_260101_x.nc4",
        "oco2_LtCO2_260230_x.nc4",
    ):
        try:
            oco2_day_from_name(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad} phải bị từ chối")
