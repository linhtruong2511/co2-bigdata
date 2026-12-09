from datetime import date, datetime

import pytest

from co2.storage import BUCKETS, paths

D = date(2024, 1, 5)


# Khớp từng dòng ví dụ trong architecture.md mục 6.
@pytest.mark.parametrize(
    ("actual", "expected"),
    [
        (
            paths.raw_oco2("v11.2r", D, "oco2_LtCO2_240105.nc4"),
            "raw/oco2/v11.2r/2024/01/05/oco2_LtCO2_240105.nc4",
        ),
        (paths.raw_era5(D, "t2m"), "raw/era5/2024/01/05/era5_t2m.nc"),
        (paths.raw_station("batch_001", "hanoi.csv"), "raw/stations/batch_001/hanoi.csv"),
        (paths.grid_xco2_zarr(), "processed/grid/xco2_daily_0p1deg.zarr"),
        (paths.grid_xco2_monthly_zarr(), "processed/grid/xco2_monthly_0p1deg.zarr"),
        (paths.grid_aux_zarr(), "processed/grid/aux_daily_0p1deg.zarr"),
        (paths.soundings_root(), "processed/soundings"),
        (
            paths.soundings_month_dir("oco2", 2024, 1),
            "processed/soundings/source=oco2/year=2024/month=01",
        ),
        (
            paths.soundings_parquet("oco2", D),
            "processed/soundings/source=oco2/year=2024/month=01/part-20240105.parquet",
        ),
        (paths.stations_parquet(), "processed/stations/stations.parquet"),
        (paths.station_measurements_parquet(), "processed/stations/measurements/part-0.parquet"),
        (paths.training_collocated_parquet(), "processed/training/collocated_v1/part-0.parquet"),
        (paths.xco2_daily_cog(D, "idw"), "products/xco2/daily/2024/01/xco2_20240105_midw.tif"),
        (
            paths.xco2_unc_daily_cog(D, "idw"),
            "products/xco2/daily/2024/01/xco2unc_20240105_midw.tif",
        ),
        (
            paths.xco2_monthly_cog(2024, 1, "xgb-3"),
            "products/xco2/monthly/2024/xco2_202401_mxgb-3.tif",
        ),
        (
            paths.xco2_unc_monthly_cog(2024, 1, "idw"),
            "products/xco2/monthly/2024/xco2unc_202401_midw.tif",
        ),
    ],
)
def test_matches_architecture(actual, expected):
    assert actual == expected


@pytest.mark.parametrize("v", ["v11.2r", "V11.2r", "11.2r"])
def test_version_is_normalized(v):
    assert paths.raw_oco2(v, D, "f.nc4").startswith("raw/oco2/v11.2r/")
    assert paths.normalize_version(v) == "v11.2r"


@pytest.mark.parametrize("bad", ["", "v", "11/2", "../x"])
def test_normalize_version_rejects_bad(bad):
    with pytest.raises(ValueError):
        paths.normalize_version(bad)


def test_datetime_is_accepted_as_date():
    assert paths.raw_era5(datetime(2024, 1, 5, 13, 30), "t2m") == "raw/era5/2024/01/05/era5_t2m.nc"


@pytest.mark.parametrize(("deg", "tag"), [(0.1, "0p1deg"), (0.25, "0p25deg"), (1, "1deg")])
def test_res_tag(deg, tag):
    assert paths.res_tag(deg) == tag


def test_res_tag_rejects_non_positive():
    with pytest.raises(ValueError):
        paths.res_tag(0)


@pytest.mark.parametrize("bad", ["", "../x", "a/b", "a b", ".hidden", "a..b", "x\\y"])
def test_rejects_unsafe_file_name(bad):
    with pytest.raises(ValueError):
        paths.raw_oco2("v11.2r", D, bad)


@pytest.mark.parametrize("bad", ["", "a_b", "a/b", "../m"])
def test_rejects_bad_model(bad):
    with pytest.raises(ValueError):
        paths.xco2_daily_cog(D, bad)


@pytest.mark.parametrize("month", [0, 13])
def test_rejects_bad_month(month):
    with pytest.raises(ValueError):
        paths.soundings_month_dir("oco2", 2024, month)
    with pytest.raises(ValueError):
        paths.xco2_monthly_cog(2024, month, "idw")


def test_every_path_starts_with_a_known_bucket():
    samples = [
        paths.raw_oco2("v11.2r", D, "f.nc4"),
        paths.grid_xco2_zarr(),
        paths.xco2_monthly_cog(2024, 1, "idw"),
    ]
    for p in samples:
        assert paths.split_bucket(p)[0] in BUCKETS


def test_split_bucket_and_to_url():
    assert paths.split_bucket("raw/oco2/x.nc4") == ("raw", "oco2/x.nc4")
    assert paths.to_url("raw/oco2/x.nc4") == "s3://raw/oco2/x.nc4"
    for bad in ["raw", "raw/", "/x"]:
        with pytest.raises(ValueError):
            paths.split_bucket(bad)


def test_station_measurements_of():
    assert (
        paths.station_measurements_of("QN_TNMT_KHICLN")
        == "processed/stations/measurements/station_id=QN_TNMT_KHICLN/part-0.parquet"
    )


@pytest.mark.parametrize("bad", ["../x", "a b", "", "a/b"])
def test_station_measurements_of_rejects_bad_id(bad):
    with pytest.raises(ValueError):
        paths.station_measurements_of(bad)


def test_raw_gosat2_and_grid_by_source():
    d = date(2021, 1, 20)
    assert (
        paths.raw_gosat2("0220", d, "GOSAT2TFTS220210120_02SWFPV0220000018.h5")
        == "raw/gosat2/v0220/2021/01/20/GOSAT2TFTS220210120_02SWFPV0220000018.h5"
    )
    assert paths.grid_xco2_zarr(0.1) == "processed/grid/xco2_daily_0p1deg.zarr"
    assert paths.grid_xco2_zarr(0.1, source="oco2") == "processed/grid/xco2_daily_0p1deg.zarr"
    assert (
        paths.grid_xco2_zarr(0.1, source="gosat2") == "processed/grid/gosat2/xco2_daily_0p1deg.zarr"
    )
    assert (
        paths.grid_xco2_monthly_zarr(0.1, source="gosat2")
        == "processed/grid/gosat2/xco2_monthly_0p1deg.zarr"
    )


def test_raw_acos_oco3_follow_the_same_layout_as_oco2():
    d = date(2019, 8, 1)
    assert paths.raw_oco3("11r", d, "oco3_LtCO2_190801_x.nc4") == (
        "raw/oco3/v11r/2019/08/01/oco3_LtCO2_190801_x.nc4"
    )
    assert paths.raw_acos("V11.0", d, "acos_LtCO2_190801_x.nc4") == (
        "raw/acos/v11.0/2019/08/01/acos_LtCO2_190801_x.nc4"
    )
    assert paths.raw_sounding("oco2", "11.3r", d, "f.nc4") == paths.raw_oco2("11.3r", d, "f.nc4")


def test_raw_sounding_rejects_unsafe_segments():
    d = date(2019, 8, 1)
    for source in ("../x", "a/b", ""):
        with pytest.raises(ValueError):
            paths.raw_sounding(source, "v1", d, "f.nc4")
    with pytest.raises(ValueError):
        paths.raw_oco3("11r", d, "../f.nc4")


def test_raw_era5_day():
    assert paths.raw_era5_day(date(2026, 1, 15), "era5_sl_20260115.nc") == (
        "raw/era5/2026/01/15/era5_sl_20260115.nc"
    )
    with pytest.raises(ValueError):
        paths.raw_era5_day(date(2026, 1, 15), "a/b.nc")
