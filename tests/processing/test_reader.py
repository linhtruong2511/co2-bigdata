"""Reader: tải RAW từ S3 về thư mục tạm riêng, so checksum, đọc + cắt AOI, luôn dọn tệp tạm."""

from __future__ import annotations

import hashlib
from datetime import date

import numpy as np
import pytest

from co2 import domain
from co2.ingestion import ingest_local_file
from co2.processing import reader as reader_module
from co2.processing.discover import RawTask, discover
from co2.processing.reader import read_lite, read_raw
from co2.storage import ChecksumMismatch, get_filesystem

NAME = "oco2_LtCO2_260101_B11300Ar_260529211516s.nc4"
DAY = date(2026, 1, 1)
COLUMNS = ["time", "lat", "lon", "xco2", "xco2_uncertainty", "xco2_quality_flag"]


def _write_h5(path, **arrays):
    import h5py

    with h5py.File(path, "w") as f:
        for k, v in arrays.items():
            f[k] = v
    return path


# --- read_lite: tệp cục bộ, không cần hạ tầng ------------------------------------------------


def test_read_lite_cuts_aoi_and_keeps_columns(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / NAME, day=DAY)  # 6 sounding, 4 trong AOI
    df, n_total = read_lite(p)
    assert n_total == 6 and len(df) == 4
    assert list(df.columns) == COLUMNS
    assert df["lat"].dtype == np.float32 and df["lon"].dtype == np.float32
    assert df["time"].dt.tz is not None
    assert df["lat"].between(5, 25).all() and df["lon"].between(100, 118).all()


def test_read_lite_with_no_sounding_in_aoi(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / NAME, day=DAY, lat=(-30.0, 50.0), lon=(120.0, 0.0))
    df, n_total = read_lite(p)
    assert n_total == 2 and len(df) == 0
    assert list(df.columns) == COLUMNS


def test_read_lite_forces_float32_coordinates(tmp_path):
    p = _write_h5(
        tmp_path / "f64.nc4",
        latitude=np.array([10.0, 11.0]),  # float64
        longitude=np.array([105.0, 106.0]),
        time=np.array([1.7e9, 1.7e9 + 1]),
        xco2=np.array([410.0, 411.0]),
        xco2_uncertainty=np.array([0.5, 0.5]),
        xco2_quality_flag=np.array([0, 0], dtype="i1"),
    )
    df, _ = read_lite(p)
    assert df["lat"].dtype == np.float32 and df["lon"].dtype == np.float32


def test_read_lite_includes_sounding_id_when_present(tmp_path):
    p = _write_h5(
        tmp_path / "sid.nc4",
        latitude=np.array([10.0]),
        longitude=np.array([105.0]),
        time=np.array([1.7e9]),
        xco2=np.array([410.0]),
        xco2_uncertainty=np.array([0.5]),
        xco2_quality_flag=np.array([0], dtype="i1"),
        sounding_id=np.array([2026010100000001], dtype="u8"),
    )
    df, _ = read_lite(p)
    assert df["sounding_id"].tolist() == [2026010100000001]


def test_read_lite_missing_variable_raises(tmp_path, make_lite_file):
    p = make_lite_file(tmp_path / NAME, day=DAY, drop="xco2")
    with pytest.raises(KeyError):
        read_lite(p)


# --- read_raw: qua S3 thật ------------------------------------------------------------------


@pytest.fixture
def task(migrated, raw_version, tmp_path, make_lite_file) -> RawTask:
    lite = make_lite_file(tmp_path / "src" / NAME, day=DAY)
    ingest_local_file(lite, version=raw_version, engine=migrated)
    (t,) = discover(DAY, DAY, version=raw_version, engine=migrated)
    return t


@pytest.mark.integration
def test_read_raw_roundtrip_and_cleans_tmp(task, tmp_path):
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    r = read_raw(task, domain.AOI, tmp_root=tmp)
    assert r.n_total == 6 and len(r.df) == 4
    assert r.download_s >= 0 and r.read_s >= 0
    assert list(tmp.iterdir()) == []  # thư mục tạm đã xóa


@pytest.mark.integration
def test_each_call_uses_its_own_tmp_dir(task, tmp_path, monkeypatch):
    seen = []
    real = reader_module.download_file

    def spy(key, local, **kw):
        seen.append(local)
        return real(key, local, **kw)

    monkeypatch.setattr(reader_module, "download_file", spy)
    read_raw(task, tmp_root=tmp_path)
    read_raw(task, tmp_root=tmp_path)
    assert len(seen) == 2 and seen[0].parent != seen[1].parent  # tên thư mục duy nhất mỗi lần


@pytest.mark.integration
def test_checksum_mismatch_fails_and_cleans_tmp(task, tmp_path):
    bad = RawTask(**{**task.__dict__, "checksum": "0" * 64})
    with pytest.raises(ChecksumMismatch):
        read_raw(bad, tmp_root=tmp_path)
    assert list(tmp_path.glob("co2_read_*")) == []


@pytest.mark.integration
def test_missing_object_raises_and_cleans_tmp(task, tmp_path):
    gone = RawTask(**{**task.__dict__, "object_key": task.object_key + ".missing"})
    with pytest.raises(FileNotFoundError):
        read_raw(gone, tmp_root=tmp_path)
    assert list(tmp_path.glob("co2_read_*")) == []


@pytest.mark.integration
def test_corrupt_object_cleans_tmp(task, tmp_path):
    # Object trên S3 không phải HDF5 nhưng checksum khớp (không thể xảy ra qua M1; chỉ để chắc
    # chắn tệp tạm được dọn khi bước đọc lỗi)
    junk = b"khong phai hdf5"
    key = task.object_key + ".junk"
    get_filesystem().pipe_file(key, junk)
    bad = RawTask(
        **{**task.__dict__, "object_key": key, "checksum": hashlib.sha256(junk).hexdigest()}
    )
    with pytest.raises(OSError):
        read_raw(bad, tmp_root=tmp_path)
    assert list(tmp_path.glob("co2_read_*")) == []
