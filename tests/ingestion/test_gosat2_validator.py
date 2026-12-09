"""Test validator GOSAT-2 HDF5 trên tệp giả lập nhỏ; không cần Postgres/S3."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pytest

from co2.domain import GOSAT2_VARS
from co2.ingestion.validator import validate_gosat2
from co2.storage.raw_io import file_sha256

DAY = date(2021, 1, 20)


def make_gosat2_file(
    path: Path,
    *,
    day: date = DAY,
    lat=(10.0, 12.0, -50.0),
    lon=(105.0, 108.0, 170.0),
    times: list[bytes] | None = None,
    drop: str | None = None,
) -> Path:
    import h5py

    n = len(lat)
    if times is None:
        times = [f"{day:%Y-%m-%d}T00:0{i}:00.123456Z".encode("ascii") for i in range(n)]
    datasets = {
        "SoundingGeometry/latitude": np.asarray(lat, dtype="f4"),
        "SoundingGeometry/longitude": np.asarray(lon, dtype="f4"),
        "SoundingAttribute/observationTime": np.asarray(times, dtype="|S27"),
        "SoundingAttribute/soundingUniqueID": np.asarray(
            [f"{day:%Y%m%d}_082_{i:04d}".encode("ascii") for i in range(n)], dtype="|S17"
        ),
        "RetrievalResult/xco2": np.linspace(412.0, 415.0, n, dtype="f4"),
        "RetrievalResult/xco2_uncert": np.full(n, 0.6, dtype="f4"),
        "RetrievalResult/xco2_quality_flag": np.zeros(n, dtype="i1"),
    }
    with h5py.File(path, "w") as f:
        for k, arr in datasets.items():
            if k == drop:
                continue
            f[k] = arr
    return path


def test_valid_gosat2_file(tmp_path):
    p = make_gosat2_file(tmp_path / "GOSAT2TFTS220210120_02SWFPV0220000018.h5")
    v = validate_gosat2(p, day=DAY)
    assert v.ok and v.reject_reason is None
    assert v.checksum == file_sha256(p)
    assert v.info.n_total == 3 and v.info.n_aoi == 2
    assert v.info.footprint.bounds == (105.0, 10.0, 108.0, 12.0)
    assert v.info.time_start == datetime(2021, 1, 20, 0, 0, 0, 123456, tzinfo=UTC)


@pytest.mark.parametrize("missing", list(GOSAT2_VARS.values()))
def test_gosat2_missing_var_rejected(tmp_path, missing):
    p = make_gosat2_file(tmp_path / "m.h5", drop=missing)
    v = validate_gosat2(p, day=DAY)
    assert not v.ok and "thiếu biến" in v.reject_reason


def test_gosat2_invalid_times_rejected(tmp_path):
    p = make_gosat2_file(tmp_path / "bad_t.h5", times=[b'"-"', b'"-"', b'"-"'])
    v = validate_gosat2(p, day=DAY)
    assert not v.ok and "mốc thời gian" in v.reject_reason


def test_gosat2_wrong_day_rejected(tmp_path):
    p = make_gosat2_file(tmp_path / "wrong_day.h5", day=date(2021, 1, 20))
    v = validate_gosat2(p, day=date(2021, 1, 21))
    assert not v.ok and "không thuộc ngày" in v.reject_reason


def test_ingest_local_file_auto_detects_oco2_v112_and_gosat2(tmp_path, monkeypatch, make_lite_file):
    from types import SimpleNamespace

    from co2.ingestion import registrar

    uploaded = []
    registered = []
    monkeypatch.setattr(registrar, "get_raw_file", lambda **kw: None)
    monkeypatch.setattr(
        registrar,
        "upload_file",
        lambda p, key, **kw: uploaded.append(key) or SimpleNamespace(transferred=True),
    )

    def fake_register(**kw):
        registered.append(kw)
        return SimpleNamespace(id=len(registered), created=True)

    monkeypatch.setattr(registrar, "register_raw_file", fake_register)

    oco = make_lite_file(
        tmp_path / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4",
        day=date(2023, 2, 1),
    )
    r_oco = registrar.ingest_local_file(oco)
    assert r_oco.status == "REGISTERED"
    assert (
        r_oco.object_key
        == "raw/oco2/v11.2r/2023/02/01/oco2_LtCO2_230201_B11210Ar_240918225510s.nc4"
    )
    assert registered[0]["source"] == "oco2" and registered[0]["version"] == "11.2r"

    gos = make_gosat2_file(
        tmp_path / "GOSAT2TFTS220210120_02SWFPV0220000018.h5",
        day=date(2021, 1, 20),
    )
    r_gos = registrar.ingest_local_file(gos)
    assert r_gos.status == "REGISTERED"
    assert (
        r_gos.object_key
        == "raw/gosat2/v0220/2021/01/20/GOSAT2TFTS220210120_02SWFPV0220000018.h5"
    )
    assert registered[1]["source"] == "gosat2" and registered[1]["version"] == "0220"
