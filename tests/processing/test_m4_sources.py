"""M4 cho ACOS GOSAT và OCO-3 (cùng định dạng Lite): RAW tổng hợp → lưới Zarr riêng + sounding.

Chạy trên Postgres tạm + S3 thật với tiền tố tạm (``layout``) và ``version`` ngẫu nhiên: không đụng
dữ liệu thật.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from sqlalchemy import select

from co2 import domain
from co2.ingestion import ingest_local_file
from co2.processing import Params
from co2.processing.discover import discover
from co2.processing.pipeline import run
from co2.storage import get_filesystem, zarr_io
from co2.storage.models import ProcessingRun
from co2.storage.parquet_io import read_geoparquet_dir

pytestmark = pytest.mark.integration

P = Params(res_deg=0.5)
D1, D2 = date(2026, 1, 1), date(2026, 1, 2)
NAME = {
    "oco3": lambda d: f"oco3_LtCO2_{d:%y%m%d}_B11080Ar_261203184149s.nc4",
    "acos": lambda d: f"acos_LtCO2_{d:%y%m%d}_v300301_B11.0_261106175423c.nc4",
}
# Mọi sounding nằm ngoài AOI (quỹ đạo không qua Việt Nam): tệp vẫn hợp lệ, không có ô nào
OUT_OF_AOI = {"lat": (-30.0, 50.0), "lon": (120.0, 0.0)}


@pytest.fixture
def ver():
    v = f"vtest{uuid.uuid4().hex[:8]}"
    yield v
    fs = get_filesystem()
    fs.invalidate_cache()
    for s in ("oco3", "acos"):
        if fs.exists(f"raw/{s}/{v}"):
            fs.rm(f"raw/{s}/{v}", recursive=True)


@pytest.mark.parametrize("source", ["oco3", "acos"])
def test_new_source_runs_through_m4_into_its_own_grid_and_partition(
    source, ver, migrated, layout, tmp_path, make_lite_file
):
    for d in (D1, D2):
        p = make_lite_file(tmp_path / "src" / NAME[source](d), day=d)
        assert ingest_local_file(p, version=ver, engine=migrated).status == "REGISTERED"

    tasks = discover(D1, D2, source=source, engine=migrated)
    assert [(t.source, t.version, t.day) for t in tasks] == [(source, ver, D1), (source, ver, D2)]

    (tmp_path / "tmp").mkdir()
    s = run(D1, D2, P, source=source, layout=layout, engine=migrated, tmp_root=tmp_path / "tmp")
    assert (s.n_files, s.ok, s.n_errors, s.n_soundings) == (2, 2, 0, 8)

    ds = zarr_io.open_grid(layout.grid_zarr(P.res_deg, source=source))
    try:
        assert ds.attrs["source"] == source
        assert int(ds.sel(time=str(D1))["n_obs"].sum()) == 4
    finally:
        ds.close()
    g = read_geoparquet_dir(layout.soundings_month(source, 2026, 1))
    assert len(g) == 8 and set(g["source"]) == {source}
    # lưới của nguồn này không lẫn vào lưới OCO-2
    assert not get_filesystem().exists(layout.grid_zarr(P.res_deg, source="oco2"))

    with migrated.connect() as c:
        rows = c.execute(select(ProcessingRun)).all()
    assert [(r.stage, r.status) for r in rows] == [("grid", "OK")] * 2


@pytest.mark.parametrize("source", ["oco3", "acos"])
def test_file_with_no_sounding_in_aoi_is_registered_with_null_footprint_and_processes_ok(
    source, ver, migrated, layout, tmp_path, make_lite_file
):
    from sqlalchemy import text

    p = make_lite_file(tmp_path / "src" / NAME[source](D1), day=D1, **OUT_OF_AOI)
    assert ingest_local_file(p, version=ver, engine=migrated).status == "REGISTERED"
    with migrated.connect() as c:
        status, no_footprint = c.execute(
            text("SELECT status, footprint IS NULL FROM raw_files WHERE source = :s"), {"s": source}
        ).one()
    assert (status, no_footprint) == ("REGISTERED", True)

    (tmp_path / "tmp").mkdir()
    s = run(D1, D1, P, source=source, layout=layout, engine=migrated, tmp_root=tmp_path / "tmp")
    assert (s.n_files, s.ok, s.n_errors, s.n_soundings) == (1, 1, 0, 0)
    with migrated.connect() as c:
        [r] = c.execute(select(ProcessingRun)).all()
    assert (r.status, r.n_total, r.n_aoi, r.n_qc, r.n_cells) == ("OK", 2, 0, 0, 0)


def test_sources_do_not_see_each_others_raw_files(ver, migrated, tmp_path, make_lite_file):
    for source in ("oco3", "acos"):
        p = make_lite_file(tmp_path / "src" / NAME[source](D1), day=D1)
        ingest_local_file(p, version=ver, engine=migrated)
    assert len(discover(D1, D1, source="oco3", engine=migrated)) == 1
    assert len(discover(D1, D1, source="acos", engine=migrated)) == 1
    assert discover(D1, D1, source="oco2", engine=migrated) == []
    assert domain.default_product_for("oco3") != domain.default_product_for("acos")
