"""M4.6 ERA5 → lưới phụ trợ: hàm thuần (không cần hạ tầng) và ``run_aux`` trên Postgres tạm + S3 thật.

Tệp ERA5 không có ``version`` trong đường dẫn RAW (``raw/era5/YYYY/MM/DD/...``), nên test dùng ngày
rất xa (2014-10) và chỉ xóa đúng object mình tạo; nếu object thật đã có ở ngày đó thì bỏ qua test.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest
from sqlalchemy import select
from tests.helpers_era5 import FakeCdsClient, make_era5_ds, write_day_file

from co2 import domain
from co2.ingestion import ingest_local_file, run_ingest
from co2.ingestion.connectors import CdsEra5Connector
from co2.ingestion.connectors.cds_era5 import file_name_for
from co2.processing import auxiliary as aux
from co2.processing.discover import discover
from co2.processing.params import AuxParams, Params
from co2.storage import get_filesystem, list_raw_files, paths, zarr_io
from co2.storage.models import ProcessingRun

P = AuxParams(res_deg=0.5)  # lưới 40 × 36 cho nhanh
D1, D2 = date(2014, 10, 1), date(2014, 10, 2)


# ---------------------------------------------------------------- AuxParams
def test_aux_params_hash_is_stable_and_sensitive():
    assert AuxParams().hash() == AuxParams().hash() and len(AuxParams().hash()) == 12
    assert AuxParams(overpass_hour_utc=5).hash() != AuxParams().hash()
    assert AuxParams(res_deg=0.5).hash() != AuxParams().hash()
    assert AuxParams(version="2").hash() != AuxParams().hash()


def test_aux_hash_does_not_depend_on_xco2_qc_thresholds():
    """Đổi ngưỡng QC của XCO2 làm xử lý lại XCO2 nhưng không được làm xử lý lại ERA5."""
    assert Params(xco2_max=500.0).hash() != Params().hash()
    assert AuxParams().grid() == Params(aoi=domain.AOI, res_deg=domain.GRID_RES_DEG)


def test_aux_params_validation():
    with pytest.raises(ValueError, match="overpass_hour_utc"):
        AuxParams(overpass_hour_utc=24)
    with pytest.raises(ValueError):
        AuxParams(res_deg=0.7)  # AOI không chia hết
    assert AuxParams().shape == (200, 180)


# ---------------------------------------------------------------- hàm thuần
def test_interp_matrix_is_exact_for_linear_functions():
    src = np.arange(0.0, 10.01, 0.25)
    dst = np.array([0.0, 0.1, 3.33, 9.99, 10.0])
    m = aux.interp_matrix(src, dst)
    assert np.allclose(m.sum(axis=1), 1.0) and m.shape == (5, len(src))
    assert np.allclose(m @ (3 * src + 2), 3 * dst + 2)


def test_interp_matrix_rejects_extrapolation():
    with pytest.raises(ValueError, match="vượt phạm vi nguồn"):
        aux.interp_matrix(np.arange(5.0, 20.1, 0.25), np.array([4.95, 5.05]))


def test_regrid_day_shapes_and_variables():
    out = aux.regrid_day(make_era5_ds([D1]), P)
    assert set(out) == set(aux.OUT_VARS) and len(out) == 11
    assert all(a.shape == (40, 36) and a.dtype == np.float32 for a in out.values())


def test_regrid_day_is_exact_for_a_linear_field():
    """ERA5 0,25° → ô 0,5° bằng nội suy tuyến tính đôi: hàm tuyến tính của (lat, lon) được tái tạo đúng."""
    f = lambda v, h, la, lo: (250.0 + 0.5 * la + 0.1 * lo).astype("f4")
    out = aux.regrid_day(make_era5_ds([D1], field=f), P)
    lat, lon = (np.arange(n) * 0.5 + 0.25 + o for n, o in ((40, 5.0), (36, 100.0)))
    want = 250.0 + 0.5 * lat[:, None] + 0.1 * lon[None, :]
    assert np.allclose(out["t2m_mean"], want, atol=1e-3)
    assert np.allclose(out["t2m_op"], want, atol=1e-3)
    assert out["t2m_mean"][0, 0] == pytest.approx(250.0 + 0.5 * 5.25 + 0.1 * 100.25, abs=1e-3)


def test_regrid_day_mean_overpass_hour_and_precipitation_sum():
    # giá trị = nền + 0,001·giờ ⇒ trung bình 24 h = nền + 0,0115; tại 06 UTC = nền + 0,006
    out = aux.regrid_day(make_era5_ds([D1]), P)
    assert np.allclose(out["blh_mean"], 500.0 + 0.0115, atol=1e-3)
    assert np.allclose(out["blh_op"], 500.0 + 0.006, atol=1e-3)
    assert np.allclose(out["tp_sum"], 24 * 0.0001 + 0.001 * sum(range(24)), atol=1e-6)
    out5 = aux.regrid_day(make_era5_ds([D1]), AuxParams(res_deg=0.5, overpass_hour_utc=5))
    assert np.allclose(out5["blh_op"], 500.0 + 0.005, atol=1e-3)


def test_regrid_day_accepts_ascending_latitude_and_time_dim_name():
    ds = make_era5_ds([D1], lat=np.arange(5.0, 25.01, 0.25), tname="time")
    assert aux.regrid_day(ds, P)["u10_mean"].shape == (40, 36)


def test_regrid_day_collapses_expver():
    out = aux.regrid_day(make_era5_ds([D1], expver=True), P)
    assert np.isfinite(out["t2m_mean"]).all()


@pytest.mark.parametrize(
    ("kw", "match"),
    [
        ({"vars_": ["u10", "v10", "t2m", "blh", "sp"]}, "thiếu biến ERA5"),
        ({"hours": range(23)}, "đủ 24 giờ"),
        ({"nan_var": "t2m"}, "không hữu hạn"),
        ({"lat": np.arange(20, 4.99, -0.25)}, "vượt phạm vi nguồn"),
    ],
)
def test_regrid_day_rejects_bad_input(kw, match):
    with pytest.raises(ValueError, match=match):
        aux.regrid_day(make_era5_ds([D1], **kw), P)


# ---------------------------------------------------------------- run_aux (hạ tầng thật)
integration = pytest.mark.integration


@pytest.fixture
def era5_days():
    fs = get_filesystem()
    keys = [paths.raw_era5_day(d, file_name_for(d)) for d in (D1, D2)]
    fs.invalidate_cache()
    if any(fs.exists(k) for k in keys):
        pytest.skip("đã có object ERA5 thật ở ngày thử nghiệm; không ghi đè")
    yield (D1, D2)
    fs.invalidate_cache()
    for k in keys:
        if fs.exists(k):
            fs.rm(k)


@pytest.fixture
def env(migrated, era5_days, layout, tmp_path):
    class Env:
        engine = migrated
        lay = layout
        tmp = tmp_path / "tmp"

        def add(self, day):
            p = write_day_file(tmp_path / "src" / file_name_for(day), day)
            return ingest_local_file(p, source="era5", engine=migrated)

        def run(self, params=P, **kw):
            kw.setdefault("tmp_root", self.tmp)
            return aux.run_aux(D1, D2, params, layout=layout, engine=migrated, **kw)

        def runs(self):
            with migrated.connect() as c:
                return c.execute(select(ProcessingRun).order_by(ProcessingRun.id)).all()

        def grid(self, day):
            ds = zarr_io.open_grid(layout.grid_aux_zarr(P.res_deg))
            try:
                return ds.sel(time=str(day)).load()
            finally:
                ds.close()

    e = Env()
    e.tmp.mkdir()
    for d in (D1, D2):
        assert e.add(d).status == "REGISTERED"
    return e


@integration
def test_ingest_local_file_registers_era5_under_its_source(env):
    [r1, _] = sorted(list_raw_files(source="era5", engine=env.engine), key=lambda r: r.file_name)
    assert (r1.source, r1.product, r1.version, r1.status) == (
        "era5",
        "single-levels",
        "v1",
        "REGISTERED",
    )
    assert r1.object_key == "raw/era5/2014/10/01/era5_sl_20141001.nc"
    assert r1.time_start.isoformat() == "2014-10-01T00:00:00+00:00"
    assert r1.time_end.isoformat() == "2014-10-01T23:00:00+00:00"
    tasks = discover(D1, D2, source="era5", engine=env.engine)
    assert [(t.source, t.day, t.version) for t in tasks] == [("era5", D1, "v1"), ("era5", D2, "v1")]


@integration
def test_run_aux_writes_zarr_and_records_runs(env):
    s = env.run()
    assert (s.n_files, s.skipped, s.ok, s.n_errors) == (2, 0, 2, 0)
    assert s.ok_days == [D1, D2] and s.wall_s > 0 and "m4.6" in s.format()

    want = aux.regrid_day(make_era5_ds([D1]), P)
    got = env.grid(D1)
    assert set(got.data_vars) == set(aux.OUT_VARS)
    for v in aux.OUT_VARS:
        assert np.allclose(got[v].values, want[v], atol=1e-4), v
    assert float(env.grid(date(2014, 10, 3))["t2m_mean"].isnull().all()) == 1.0  # ngày chưa có tệp

    ds = zarr_io.open_grid(env.lay.grid_aux_zarr(P.res_deg))
    try:
        assert ds.attrs["source"] == "era5" and ds.attrs["overpass_hour_utc"] == 6
        assert ds.t2m_op.attrs["units"] == "K"
    finally:
        ds.close()

    rows = env.runs()
    assert [(r.stage, r.status, r.params_hash, r.n_total, r.n_cells) for r in rows] == [
        ("aux", "OK", P.hash(), 24, 40 * 36)
    ] * 2
    assert list(env.tmp.iterdir()) == []  # không để lại thư mục tạm


@integration
def test_run_aux_is_idempotent_force_and_param_change_reprocess(env):
    env.run()
    again = env.run()
    assert (again.n_files, again.skipped, again.ok) == (2, 2, 0) and len(env.runs()) == 2

    forced = env.run(force=True)
    assert (forced.skipped, forced.ok) == (0, 2) and len(env.runs()) == 4

    p2 = AuxParams(res_deg=0.5, overpass_hour_utc=5)
    changed = env.run(p2)
    assert (changed.skipped, changed.ok) == (0, 2)
    assert {r.params_hash for r in env.runs()} == {P.hash(), p2.hash()}


@integration
def test_run_aux_isolates_a_failing_day_and_retries_only_it(env, monkeypatch):
    real = aux.regrid_day

    def flaky(ds, params=None):
        day = str(ds[("valid_time" if "valid_time" in ds.coords else "time")].values[0])[:10]
        if day == "2014-10-02":
            raise ValueError("ERA5 hỏng giả lập")
        return real(ds, params)

    monkeypatch.setattr(aux, "regrid_day", flaky)
    s = env.run()
    assert (s.ok, s.n_errors, s.ok_days) == (1, 1, [D1])
    assert s.errors[0][0] == "era5_sl_20141002.nc" and "ERA5 hỏng" in s.errors[0][1]
    assert [r.status for r in env.runs()] == ["OK", "ERROR"]

    monkeypatch.setattr(aux, "regrid_day", real)
    retry = env.run()  # lần sau tự thử lại đúng ngày lỗi
    assert (retry.n_files, retry.skipped, retry.ok) == (2, 1, 1) and retry.ok_days == [D2]


@integration
def test_run_aux_without_files_is_a_noop(migrated, layout):
    s = aux.run_aux(D1, D2, P, layout=layout, engine=migrated)
    assert (s.n_files, s.ok, s.n_errors) == (0, 0, 0)
    assert not get_filesystem().exists(
        layout.grid_aux_zarr(P.res_deg)
    )  # chưa tạo Zarr khi không có việc


@integration
def test_run_ingest_era5_end_to_end_with_fake_cds(env_ingest):
    migrated, tmp_path = env_ingest
    client = FakeCdsClient()
    kw = {"source": "era5", "engine": migrated, "tmp_root": tmp_path, "sleep": lambda s: None,
          "connector": CdsEra5Connector(client=client, today=lambda: date(2014, 12, 1))}  # fmt: skip
    s = run_ingest(start=D1, end=D2, today=date(2014, 12, 1), **kw)
    assert (s.source, s.found, s.registered, len(s.rejected), len(s.failed)) == ("era5", 2, 2, 0, 0)
    assert len(client.calls) == 1  # một yêu cầu CDS cho cả tháng
    rows = list_raw_files(source="era5", engine=migrated)
    assert sorted(r.file_name for r in rows) == ["era5_sl_20141001.nc", "era5_sl_20141002.nc"]

    again = run_ingest(start=D1, end=D2, today=date(2014, 12, 1), **kw)
    assert (again.skipped, again.registered, len(client.calls)) == (2, 0, 1)  # không gọi CDS nữa


@integration
def test_run_ingest_era5_auth_error_stops_the_run(env_ingest):
    from tests.ingestion.test_era5_connector import _http_error

    migrated, tmp_path = env_ingest
    c = CdsEra5Connector(
        client=FakeCdsClient(fail=[_http_error(403)]), today=lambda: date(2014, 12, 1)
    )
    s = run_ingest(source="era5", start=D1, end=D2, today=date(2014, 12, 1), engine=migrated,
                   tmp_root=tmp_path, connector=c, sleep=lambda s: None)  # fmt: skip
    assert s.auth_error and "CDSAPI_KEY" in s.auth_error and s.registered == 0
    assert list_raw_files(source="era5", engine=migrated) == []


@pytest.fixture
def env_ingest(migrated, era5_days, tmp_path):
    return migrated, tmp_path
