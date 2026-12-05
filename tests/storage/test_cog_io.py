"""Test tích hợp COG trên S3 thật (bucket tmp)."""

import io
import uuid

import numpy as np
import pytest
import rasterio
import xarray as xr

from co2.storage import cog_io, get_filesystem

pytestmark = pytest.mark.integration


@pytest.fixture
def prefix():
    p = f"tmp/test_cog/{uuid.uuid4().hex}"
    yield p
    fs = get_filesystem()
    fs.invalidate_cache()
    if fs.exists(p):
        fs.rm(p, recursive=True)


def grid(nlat=1000, nlon=1200, res=0.01, seed=0, lat0=8.0, lon0=102.0) -> xr.DataArray:
    """Lưới (lat, lon), lat tăng dần, tọa độ là tâm ô – quy ước giống lưới Zarr."""
    rng = np.random.default_rng(seed)
    arr = rng.normal(410, 2, (nlat, nlon)).astype("float32")
    arr[10:20, 10:20] = np.nan  # vùng không có dữ liệu
    return xr.DataArray(
        arr,
        dims=("lat", "lon"),
        coords={"lat": lat0 + res * np.arange(nlat), "lon": lon0 + res * np.arange(nlon)},
    )


def open_remote(path):
    return rasterio.open(io.BytesIO(get_filesystem().cat_file(path)))


def test_roundtrip_exact(prefix):
    da = grid()
    path = f"{prefix}/xco2_20240105_midw.tif"
    assert cog_io.write_cog(path, da, tags={"model": "idw", "date": "2024-01-05"}) > 0

    back = cog_io.read_cog(path)
    assert back.dims == ("lat", "lon")
    np.testing.assert_array_equal(back.values, da.values)  # kể cả NaN
    np.testing.assert_allclose(back["lat"], da["lat"])
    np.testing.assert_allclose(back["lon"], da["lon"])
    assert back.attrs["crs"] == "EPSG:4326"
    assert back.attrs["model"] == "idw" and back.attrs["date"] == "2024-01-05"
    assert np.isnan(back.attrs["nodata"])


def test_file_is_a_real_cog(prefix):
    path = f"{prefix}/x.tif"
    cog_io.write_cog(path, grid())
    with open_remote(path) as src:
        assert src.driver == "GTiff"
        assert src.profile["tiled"] is True
        assert (src.profile["blockxsize"], src.profile["blockysize"]) == (512, 512)
        assert src.compression.value == "DEFLATE"
        assert len(src.overviews(1)) >= 1  # có overview
        assert src.crs.to_epsg() == 4326
        # tâm ô góc tây-nam của lưới = (lon0, lat0) → góc tây-bắc của raster
        assert src.bounds.left == pytest.approx(102.0 - 0.005)
        assert src.bounds.top == pytest.approx(8.0 + 0.01 * 999 + 0.005)
        assert src.res == pytest.approx((0.01, 0.01))
    # cấu trúc COG: IFD/overview nằm trước dữ liệu → tệp có dấu hiệu LAYOUT=COG
    with open_remote(path) as src:
        assert src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") == "COG"


def test_north_is_up(prefix):
    """Hàng bắc nhất của lưới (lat lớn nhất) phải nằm ở hàng đầu của tệp."""
    da = grid(nlat=600, nlon=600)
    da.values[:] = 0
    da.values[-1, :] = 1.0  # lat lớn nhất
    path = f"{prefix}/n.tif"
    cog_io.write_cog(path, da)
    with open_remote(path) as src:
        first_row = src.read(1)[0]
    assert (first_row == 1.0).all()


def test_rewrite_same_path_replaces(prefix):
    path = f"{prefix}/x.tif"
    cog_io.write_cog(path, grid(seed=1))
    cog_io.write_cog(path, grid(seed=1))  # chạy lại y hệt
    cog_io.write_cog(path, grid(seed=2))  # nội dung mới
    np.testing.assert_array_equal(cog_io.read_cog(path).values, grid(seed=2).values)


def test_descending_lat_is_accepted(prefix):
    da = grid(nlat=600, nlon=600)
    flipped = da.isel(lat=slice(None, None, -1))
    path = f"{prefix}/d.tif"
    cog_io.write_cog(path, flipped)
    back = cog_io.read_cog(path)  # luôn trả về lat tăng dần
    np.testing.assert_array_equal(back.values, da.values)


def test_integer_raster_with_nodata(prefix):
    da = grid(nlat=600, nlon=600).fillna(0).astype("int16")
    path = f"{prefix}/i.tif"
    cog_io.write_cog(path, da, nodata=-9999)
    back = cog_io.read_cog(path)
    assert back.dtype == np.int16 and back.attrs["nodata"] == -9999
    np.testing.assert_array_equal(back.values, da.values)
    cog_io.write_cog(f"{prefix}/i2.tif", da)  # nodata mặc định NaN → tự bỏ với kiểu nguyên
    assert cog_io.read_cog(f"{prefix}/i2.tif").attrs["nodata"] is None


def test_small_raster_works(prefix):
    da = grid(nlat=6, nlon=8, res=0.1)
    path = f"{prefix}/s.tif"
    cog_io.write_cog(path, da)
    np.testing.assert_array_equal(cog_io.read_cog(path).values, da.values)


def test_read_missing_raises(prefix):
    with pytest.raises(FileNotFoundError):
        cog_io.read_cog(f"{prefix}/khong_co.tif")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.rename(lat="y"),
        lambda d: d.transpose("lon", "lat"),
        lambda d: d.assign_coords(lat=d.lat.values**2),
        lambda d: d.isel(lon=slice(0, 1)),
        lambda d: d.isel(lon=slice(None, None, -1)),
        lambda d: d.astype("U3"),
    ],
    ids=["ten-dim", "thu-tu-dim", "luoi-khong-deu", "mot-diem", "lon-giam", "kieu-chuoi"],
)
def test_rejects_bad_input(prefix, mutate):
    bad = mutate(grid(nlat=50, nlon=50))
    with pytest.raises(ValueError):
        cog_io.write_cog(f"{prefix}/bad.tif", bad)
    assert not get_filesystem().exists(prefix)  # lỗi thì không ghi gì


def test_rejects_wrong_suffix(prefix):
    with pytest.raises(ValueError, match="kết thúc"):
        cog_io.write_cog(f"{prefix}/x.png", grid(nlat=50, nlon=50))
