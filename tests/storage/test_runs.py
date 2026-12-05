"""Test `processing_runs`: ghi lịch sử và "cần xử lý lại không" (cần Postgres thật)."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from co2.storage.catalog import register_raw_file
from co2.storage.runs import filter_needing_processing, needs_processing, record_processing_run

pytestmark = pytest.mark.integration


@pytest.fixture
def files(migrated):
    ids = [
        register_raw_file(
            source="oco2",
            product="p",
            version="11.3r",
            file_name=f"f{i}.nc4",
            object_key=f"raw/oco2/v11.3r/f{i}.nc4",
            engine=migrated,
        ).id
        for i in range(3)
    ]
    return migrated, ids


def _run(engine, fid, h="h1", status="OK", **kw):
    error = "loi" if status == "ERROR" else None
    return record_processing_run(
        raw_file_id=fid,
        stage="grid",
        params_hash=h,
        status=status,
        error=error,
        engine=engine,
        **kw,
    )


def _need(engine, fid, h="h1", **kw):
    return needs_processing(fid, stage="grid", params_hash=h, engine=engine, **kw)


def test_new_file_needs_processing(files):
    engine, ids = files
    assert _need(engine, ids[0])


def test_ok_with_same_hash_skips(files):
    engine, ids = files
    _run(engine, ids[0])
    assert not _need(engine, ids[0])
    assert _need(engine, ids[1])  # tệp khác vẫn cần


def test_changed_params_hash_reprocesses(files):
    engine, ids = files
    _run(engine, ids[0], h="h1")
    assert _need(engine, ids[0], h="h2")
    _run(engine, ids[0], h="h2")
    assert not _need(engine, ids[0], h="h2")
    assert not _need(engine, ids[0], h="h1")  # lịch sử còn nên hash cũ vẫn tính là đã xử lý


def test_error_run_does_not_count_as_done(files):
    engine, ids = files
    _run(engine, ids[0], status="ERROR")
    assert _need(engine, ids[0])  # chạy lại sau lỗi
    _run(engine, ids[0])
    assert not _need(engine, ids[0])


def test_other_stage_is_independent(files):
    engine, ids = files
    _run(engine, ids[0])
    assert needs_processing(ids[0], stage="other", params_hash="h1", engine=engine)


def test_force_always_reprocesses(files):
    engine, ids = files
    _run(engine, ids[0])
    assert _need(engine, ids[0], force=True)


def test_history_is_append_only(files):
    engine, ids = files
    first = _run(engine, ids[0], n_total=10, n_aoi=5, n_qc=4, n_cells=3, elapsed_s=1.5)
    second = _run(engine, ids[0])
    assert first != second
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM processing_runs")).scalar_one() == 2
        row = conn.execute(
            text(
                "SELECT n_total, n_aoi, n_qc, n_cells, elapsed_s FROM processing_runs WHERE id=:i"
            ),
            {"i": first},
        ).one()
    assert tuple(row) == (10, 5, 4, 3, 1.5)


def test_filter_needing_processing_in_one_call(files):
    engine, ids = files
    _run(engine, ids[0])
    _run(engine, ids[1], status="ERROR")
    got = filter_needing_processing(
        [ids[2], ids[0], ids[1], ids[2]], stage="grid", params_hash="h1", engine=engine
    )
    assert got == [ids[2], ids[1]]  # giữ thứ tự đầu vào, bỏ trùng, bỏ tệp đã OK
    assert filter_needing_processing([], stage="grid", params_hash="h1", engine=engine) == []
    all_ids = filter_needing_processing(
        ids, stage="grid", params_hash="h1", force=True, engine=engine
    )
    assert all_ids == ids


def test_record_validates_arguments(files):
    engine, ids = files
    with pytest.raises(ValueError, match="status"):
        record_processing_run(
            raw_file_id=ids[0], stage="grid", params_hash="h", status="DONE", engine=engine
        )
    with pytest.raises(ValueError, match="error"):
        record_processing_run(
            raw_file_id=ids[0], stage="grid", params_hash="h", status="ERROR", engine=engine
        )
