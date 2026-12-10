"""Điều phối M4 (`run`) trên Postgres tạm + S3 thật: tệp RAW tổng hợp → lưới Zarr + sounding.

Mỗi test ghi vào tiền tố tạm (`layout`) và `raw_version` ngẫu nhiên; không đụng dữ liệu thật.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest
from sqlalchemy import select

from co2.ingestion import ingest_local_file
from co2.processing import Params, pipeline
from co2.processing.discover import discover
from co2.processing.pipeline import process_raw_file, run
from co2.storage import get_filesystem, zarr_io
from co2.storage.models import ProcessingRun
from co2.storage.parquet_io import read_geoparquet_dir

pytestmark = pytest.mark.integration

P = Params(res_deg=0.5)  # AOI mặc định, lưới 40 x 36 cho nhanh
D1, D2, D3 = date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)


def fname(day: date) -> str:
    return f"oco2_LtCO2_{day:%y%m%d}_B11300Ar_260529211516s.nc4"


@pytest.fixture
def env(migrated, raw_version, layout, tmp_path, make_lite_file):
    """Đăng ký 3 tệp RAW (mỗi tệp 4 sounding trong AOI) rồi trả về các tay cầm tiện dùng."""

    class Env:
        engine = migrated
        version = raw_version
        lay = layout
        tmp = tmp_path / "tmp"
        src = tmp_path / "src"

        def add(self, day, **kw):
            p = make_lite_file(self.src / fname(day), day=day, **kw)
            return ingest_local_file(p, version=raw_version, engine=migrated)

        def run(self, start=D1, end=D3, params=P, **kw):
            kw.setdefault("tmp_root", self.tmp)
            return run(
                start,
                end,
                params,
                version=raw_version,
                layout=layout,
                engine=migrated,
                **kw,
            )

        def runs(self):
            with migrated.connect() as c:
                return c.execute(select(ProcessingRun).order_by(ProcessingRun.id)).all()

        def grid(self, day, params=P):
            ds = zarr_io.open_grid(layout.grid_zarr(params.res_deg))
            try:
                return ds.sel(time=str(day)).load()
            finally:
                ds.close()

        def soundings(self, month=1):
            return read_geoparquet_dir(layout.soundings_month("oco2", 2026, month))

    e = Env()
    e.tmp.mkdir()
    for d in (D1, D2, D3):
        e.add(d)
    return e


def test_basic_run_writes_grid_soundings_and_runs(env):
    s = env.run()
    assert (s.n_files, s.skipped, s.ok, s.n_errors) == (3, 0, 3, 0)
    assert s.n_soundings == 12 and s.wall_s > 0 and s.download_s > 0 and s.compute_s >= 0

    for d in (D1, D2, D3):
        assert int(env.grid(d)["n_obs"].sum()) == 4  # 4 sounding trong AOI, QC đều đạt
    assert int(env.grid(date(2026, 1, 4))["n_obs"].sum()) == 0  # ngày không có tệp: chưa ghi

    g = env.soundings()
    assert len(g) == 12 and g["file_day"].value_counts().to_dict() == {
        "2026-01-01": 4, "2026-01-02": 4, "2026-01-03": 4,
    }  # fmt: skip

    rows = env.runs()
    assert [(r.stage, r.status, r.params_hash) for r in rows] == [("grid", "OK", P.hash())] * 3
    assert all(r.n_total == 6 and r.n_aoi == 4 and r.n_qc == 4 and r.elapsed_s > 0 for r in rows)
    assert all(r.n_cells >= 1 for r in rows)
    assert list(env.tmp.iterdir()) == []  # không để lại tệp tạm


def test_rerun_same_params_skips_everything(env):
    env.run()
    before_rows = len(env.runs())
    before = env.soundings()

    s = env.run()
    assert (s.n_files, s.skipped, s.ok) == (3, 3, 0)
    assert len(env.runs()) == before_rows  # không thêm dòng lịch sử
    assert len(env.soundings()) == len(before)


def test_changed_params_reprocess_and_record_new_hash(env):
    env.run()
    p2 = Params(res_deg=0.5, xco2_max=412.0)  # QC chặt hơn: chỉ giữ sounding XCO2 <= 412
    s = env.run(params=p2)
    assert (s.skipped, s.ok) == (0, 3)
    hashes = {r.params_hash for r in env.runs()}
    assert hashes == {P.hash(), p2.hash()} and len(env.runs()) == 6  # lịch sử chỉ thêm dòng
    assert int(env.grid(D1, p2)["n_obs"].sum()) < 4
    assert set(env.soundings()["params_hash"]) == {p2.hash()}  # sounding được thay bằng bản mới


def test_force_reprocesses_with_identical_result(env):
    env.run()
    g1, s1 = env.grid(D2), env.soundings()
    s = env.run(force=True)
    assert (s.skipped, s.ok) == (0, 3)
    np.testing.assert_array_equal(env.grid(D2)["n_obs"], g1["n_obs"])
    np.testing.assert_array_equal(env.grid(D2)["xco2_mean"], g1["xco2_mean"])
    s2 = env.soundings()
    assert len(s2) == len(s1) == 12  # không nhân đôi dòng
    assert s2["time"].tolist() == s1["time"].tolist()


def test_date_range_selects_only_those_days(env):
    s = env.run(D2, D2)
    assert (s.n_files, s.ok) == (1, 1)
    assert int(env.grid(D1)["n_obs"].sum()) == 0 and int(env.grid(D2)["n_obs"].sum()) == 4


def test_no_files_in_range_does_nothing(env):
    s = env.run(date(2025, 1, 1), date(2025, 1, 5))
    assert (s.n_files, s.ok, s.n_errors) == (0, 0, 0)
    assert not get_filesystem().exists(env.lay.prefix)  # chưa tạo cả store
    assert env.runs() == []


def test_corrupt_object_isolated_then_retried_on_next_run(env, tmp_path):
    fs = get_filesystem()
    (t2,) = discover(D2, D2, version=env.version, engine=env.engine)
    original = fs.cat_file(t2.object_key)
    fs.pipe_file(t2.object_key, b"hong")  # S3 khác danh mục → checksum lệch

    s = env.run()
    assert (s.ok, s.n_errors) == (2, 1)
    assert s.errors[0][0] == fname(D2) and "ChecksumMismatch" in s.errors[0][1]
    assert int(env.grid(D1)["n_obs"].sum()) == 4 and int(env.grid(D3)["n_obs"].sum()) == 4
    assert int(env.grid(D2)["n_obs"].sum()) == 0  # tệp lỗi không ghi gì
    assert set(env.soundings()["file_day"]) == {"2026-01-01", "2026-01-03"}
    statuses = {r.raw_file_id: r.status for r in env.runs()}
    assert sorted(statuses.values()) == ["ERROR", "OK", "OK"]
    err = next(r for r in env.runs() if r.status == "ERROR")
    assert err.error and err.n_total is None

    fs.pipe_file(t2.object_key, original)  # sửa lại tệp
    s = env.run()
    assert (s.skipped, s.ok, s.n_errors) == (2, 1, 0)  # chỉ làm lại đúng tệp lỗi
    assert int(env.grid(D2)["n_obs"].sum()) == 4 and len(env.soundings()) == 12


def test_missing_object_is_a_warning_not_an_error(env):
    (t,) = discover(D1, D1, version=env.version, engine=env.engine)
    get_filesystem().rm(t.object_key)
    s = env.run()
    assert (s.ok, s.n_errors, s.n_missing) == (2, 0, 1) and s.missing == [t.file_name]
    assert "CẢNH BÁO" in s.format()
    assert len(env.runs()) == 2  # không ghi processing_runs cho tệp đã mất (không có dòng ERROR)

    s = env.run()  # mỗi lần chạy sau vẫn chỉ cảnh báo, không lỗi
    assert (s.skipped, s.ok, s.n_errors, s.n_missing) == (2, 0, 0, 1)


def test_day_without_sounding_in_aoi_is_ok_and_clears_old_data(env):
    env.run()
    # Tệp ngày 2 được đăng ký lại dưới tên khác? Không: mô phỏng "ngày rỗng" bằng tệp mới ngày 4
    env.add(date(2026, 1, 4), lat=(-30.0, 50.0), lon=(120.0, 0.0))
    s = env.run(date(2026, 1, 4), date(2026, 1, 4))
    assert (s.ok, s.n_errors, s.n_soundings) == (1, 0, 0)
    assert int(env.grid(date(2026, 1, 4))["n_obs"].sum()) == 0
    assert len(env.soundings()) == 12  # các ngày khác nguyên vẹn
    last = env.runs()[-1]
    assert (last.status, last.n_total, last.n_aoi, last.n_qc, last.n_cells) == ("OK", 2, 0, 0, 0)


def test_qc_drops_bad_soundings(env, make_lite_file):
    import h5py

    p = make_lite_file(env.src / "bad" / fname(date(2026, 1, 5)), day=date(2026, 1, 5))
    with h5py.File(p, "r+") as f:
        f["xco2_quality_flag"][:] = np.array([0, 1, 1, 0, 0, 0], dtype="i1")  # 2 trong AOI bị loại
    ingest_local_file(p, version=env.version, engine=env.engine)
    s = env.run(date(2026, 1, 5), date(2026, 1, 5))
    r = env.runs()[-1]
    assert (
        s.ok == 1
        and (r.n_aoi, r.n_qc) == (4, 2)
        and int(env.grid(date(2026, 1, 5))["n_obs"].sum()) == 2
    )


def test_record_runs_false_leaves_history_untouched(env):
    s = env.run(record_runs=False)
    assert s.ok == 3 and env.runs() == []
    assert int(env.grid(D1)["n_obs"].sum()) == 4
    assert env.run().ok == 3  # vì không có lịch sử nên lần chạy thường vẫn xử lý đủ


def test_write_soundings_false_skips_parquet(env):
    s = env.run(write_soundings=False)
    assert s.ok == 3
    assert not get_filesystem().exists(env.lay.soundings_month("oco2", 2026, 1))
    assert int(env.grid(D1)["n_obs"].sum()) == 4


def test_driver_write_failure_is_recorded_as_error_and_not_ok(env, monkeypatch):
    real = pipeline.write_grid_day

    def flaky(params, day, grids, **kw):
        if day == D2:
            raise OSError("S3 đầy")
        return real(params, day, grids, **kw)

    monkeypatch.setattr(pipeline, "write_grid_day", flaky)
    s = env.run()
    assert (s.ok, s.n_errors) == (2, 1) and "ghi kết quả lỗi" in s.errors[0][1]
    assert sorted(r.status for r in env.runs()) == ["ERROR", "OK", "OK"]

    monkeypatch.setattr(pipeline, "write_grid_day", real)
    s = env.run()  # lần sau tự thử lại đúng ngày lỗi
    assert (s.skipped, s.ok) == (2, 1)
    assert int(env.grid(D2)["n_obs"].sum()) == 4 and len(env.soundings()) == 12


def test_worker_function_returns_error_dict_and_writes_nothing(env):
    (t,) = discover(D1, D1, version=env.version, engine=env.engine)
    ok = process_raw_file(t, P, str(env.tmp))
    assert ok["status"] == "OK" and ok["grids"]["n_obs"].sum() == 4 and len(ok["soundings"]) == 4

    bad = process_raw_file(t.__class__(**{**t.__dict__, "object_key": "raw/nope.nc4"}), P)
    assert bad["status"] == "MISSING" and "không còn trên S3" in bad["error"]
    assert not get_filesystem().exists(env.lay.prefix)  # worker không ghi gì ra S3


# --- Dask -------------------------------------------------------------------------------------


@pytest.fixture
def thread_client():
    import logging

    from dask.distributed import Client

    quiet = [logging.getLogger(n) for n in ("distributed", "tornado")]
    old_levels = [lg.level for lg in quiet]
    for lg in quiet:
        lg.setLevel(logging.CRITICAL)  # tránh ghi log lúc đóng khi pytest đã đóng luồng bắt log
    c = Client(processes=False, n_workers=2, threads_per_worker=1, dashboard_address=None)
    try:
        yield c
    finally:
        c.close()
        for lg, lv in zip(quiet, old_levels, strict=True):
            lg.setLevel(lv)


def test_dask_threads_gives_same_result_as_sequential(env, thread_client):
    s = env.run(client=thread_client)
    assert (s.ok, s.n_errors) == (3, 0)
    par = {d: env.grid(d)["n_obs"].values.copy() for d in (D1, D2, D3)}
    seq = env.run(force=True)
    assert seq.ok == 3
    for d in (D1, D2, D3):
        np.testing.assert_array_equal(env.grid(d)["n_obs"].values, par[d])
    assert len(env.soundings()) == 12


def test_dask_task_failure_is_isolated(env, thread_client, monkeypatch):
    def boom(task, params, tmp_root=None, fs=None):
        if task.day == D2:
            raise RuntimeError("worker chết")
        return process_raw_file(task, params, tmp_root, fs)

    # client.map nhận hàm theo tham chiếu tại thời điểm gọi → đổi hàm worker thành `boom`
    monkeypatch.setattr(pipeline, "process_raw_file", boom)
    s = env.run(client=thread_client)
    assert (s.ok, s.n_errors) == (2, 1)
    assert "RuntimeError" in s.errors[0][1] and s.errors[0][0] == fname(D2)
    assert sorted(r.status for r in env.runs()) == ["ERROR", "OK", "OK"]


@pytest.mark.slow
def test_dask_processes_cluster_end_to_end(env):
    from co2.processing.cluster import close_client, make_client

    client = make_client(2, dashboard=None)
    try:
        s = env.run(client=client)
    finally:
        close_client(client)
    assert (s.ok, s.n_errors) == (3, 0) and s.n_soundings == 12
    assert int(env.grid(D3)["n_obs"].sum()) == 4
