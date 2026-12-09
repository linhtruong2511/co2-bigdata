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


def test_oco2_version_from_name():
    assert domain.oco2_version_from_name("oco2_LtCO2_230201_B11210Ar_240918225510s.nc4") == "11.2r"
    assert domain.oco2_version_from_name("oco2_LtCO2_250201_B11211Ar_250327230321s.nc4") == "11.2r"
    assert domain.oco2_version_from_name("oco2_LtCO2_260101_B11300Ar_260529211516s.nc4") == "11.3r"
    with pytest.raises(ValueError):
        domain.oco2_version_from_name("foo.nc4")


def test_gosat2_day_and_version_from_name():
    n1 = "GOSAT2TFTS220210120_02SWFPV0220000018.h5"
    n2 = "GOSAT2TFTS220250113_02SWFPV0221020022.h5"
    assert domain.gosat2_day_from_name(n1) == date(2021, 1, 20)
    assert domain.gosat2_version_from_name(n1) == "0220"
    assert domain.gosat2_day_from_name(n2) == date(2025, 1, 13)
    assert domain.gosat2_version_from_name(n2) == "0221"
    for bad in ("GOSAT2TFTS220211301_02SWFPV0220.h5", "other.h5"):
        with pytest.raises(ValueError):
            domain.gosat2_day_from_name(bad)


def test_detect_sounding_source_and_dispatch():
    oco = "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4"
    gos = "GOSAT2TFTS220210120_02SWFPV0220000018.h5"
    assert domain.detect_sounding_source(oco) == "oco2"
    assert domain.detect_sounding_source(gos) == "gosat2"
    assert domain.sounding_day_from_name("gosat2", gos) == date(2021, 1, 20)
    assert domain.sounding_version_from_name("oco2", oco) == "11.2r"
    assert domain.default_product_for("oco2") == domain.OCO2_SHORT_NAME
    assert domain.default_product_for("gosat2") == domain.GOSAT2_PRODUCT


# --- bảng nguồn dữ liệu (SourceSpec) ---------------------------------------------------------

OCO3_NAME = "oco3_LtCO2_190801_B11100Ar_221019213056s.nc4"
ACOS_NAME = "acos_LtCO2_090420_v11000_230125081212s.nc4"
GOSAT2_NAME = "GOSAT2TFTS220210120_02SWFPV0220000018.h5"
ERA5_NAME = "era5_sl_20260115.nc"


def test_source_table_lists_sounding_and_aux_sources():
    assert domain.SOUNDING_SOURCES == ("oco2", "gosat2", "acos", "oco3")
    assert domain.AUX_SOURCES == ("era5",)
    assert set(domain.SOURCES) == {*domain.SOUNDING_SOURCES, *domain.AUX_SOURCES}
    for spec in domain.SOURCES.values():
        assert spec.source in domain.SOURCES and spec.product and spec.version and spec.pool


def test_earthdata_sources_have_concept_id_and_share_pool():
    earthdata = [s for s in domain.SOURCES.values() if s.transport == "earthdata"]
    assert {s.source for s in earthdata} == {"oco2", "acos", "oco3"}
    assert all(s.concept_id and s.reader == "lite" and s.validator == "lite" for s in earthdata)
    assert {s.pool for s in earthdata} == {"nasa_earthdata"}
    # GOSAT-2 (NIES) và ERA5 (CDS) mỗi nguồn một pool riêng
    assert domain.SOURCES["gosat2"].pool == "nies_gosat2"
    assert domain.SOURCES["era5"].pool == "cds_era5"


@pytest.mark.parametrize(
    ("source", "name", "day"),
    [
        ("oco2", "oco2_LtCO2_260101_B11300Ar_260529211516s.nc4", date(2026, 1, 1)),
        ("oco3", OCO3_NAME, date(2019, 8, 1)),
        ("acos", ACOS_NAME, date(2009, 4, 20)),
        ("gosat2", GOSAT2_NAME, date(2021, 1, 20)),
        ("era5", ERA5_NAME, date(2026, 1, 15)),
    ],
)
def test_source_day_from_name(source, name, day):
    assert domain.source_day_from_name(source, name) == day


@pytest.mark.parametrize(
    ("source", "bad"),
    [
        ("oco3", "oco2_LtCO2_190801_B11100Ar_x.nc4"),  # tên của nguồn khác
        ("acos", "acos_LtCO2_091301_x.nc4"),  # tháng 13
        ("oco3", "oco3_LtCO2_190230_x.nc4"),  # 30/02
        ("era5", "era5_sl_20260230.nc"),
        ("era5", "era5_sl_202601.nc"),
        ("gosat2", "GOSAT2TFTS220210120_02SWFPV0220000018.nc4"),
    ],
)
def test_source_day_from_name_rejects_bad_names(source, bad):
    with pytest.raises(ValueError):
        domain.source_day_from_name(source, bad)


def test_unknown_source_is_rejected_everywhere():
    for fn in (
        domain.source_spec,
        domain.sounding_spec,
        domain.default_product_for,
    ):
        with pytest.raises(ValueError, match="nguồn không hỗ trợ"):
            fn("khac")
    with pytest.raises(ValueError, match="nguồn không hỗ trợ"):
        domain.sounding_day_from_name("khac", "x.nc4")


def test_era5_is_not_a_sounding_source():
    with pytest.raises(ValueError, match="không phải nguồn sounding"):
        domain.sounding_spec("era5")
    with pytest.raises(ValueError, match="nguồn không hỗ trợ"):
        domain.sounding_day_from_name("era5", ERA5_NAME)
    assert domain.default_product_for("era5") == "single-levels"


def test_version_from_name_uses_build_only_where_name_encodes_it():
    # OCO-2 và GOSAT-2: phiên bản nằm trong tên tệp
    assert domain.source_version_from_name("oco2", "oco2_LtCO2_230201_B11210Ar_x.nc4") == "11.2r"
    assert domain.source_version_from_name("gosat2", GOSAT2_NAME) == "0220"
    # OCO-3, ACOS, ERA5: dùng phiên bản của bộ sản phẩm (không suy từ mã build)
    assert domain.source_version_from_name("oco3", OCO3_NAME) == domain.OCO3_VERSION
    assert domain.source_version_from_name("acos", ACOS_NAME) == domain.ACOS_VERSION
    assert domain.source_version_from_name("era5", ERA5_NAME) == domain.ERA5_VERSION


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("oco2_LtCO2_260101_B11300Ar_x.nc4", "oco2"),
        (OCO3_NAME, "oco3"),
        (ACOS_NAME, "acos"),
        (GOSAT2_NAME, "gosat2"),
        ("lạ.nc4", "oco2"),  # đuôi .nc4 lạ → oco2, sau đó bị từ chối vì tên sai
        ("lạ.h5", "gosat2"),
    ],
)
def test_detect_sounding_source(name, source):
    assert domain.detect_sounding_source(name) == source


def test_detect_sounding_source_rejects_unknown_suffix_and_era5():
    for bad in ("x.txt", ERA5_NAME):
        with pytest.raises(ValueError, match="không nhận diện"):
            domain.detect_sounding_source(bad)


def test_era5_variables_are_consistent():
    assert set(domain.ERA5_SHORT_VARS) == set(domain.ERA5_RANGES)
    assert len(domain.ERA5_VARIABLES) == len(domain.ERA5_SHORT_VARS) == 6
