"""Backup file: create/verify/restore qua `run_job` (khóa + trạng thái + hồ sơ), S3 giả bằng bộ nhớ."""

from __future__ import annotations

import shutil
from collections import namedtuple

import pytest
from tests.backup.conftest import EtagMemoryFS, put

from co2.backup import files, lock
from co2.backup.errors import BackupBusy, BackupError
from co2.backup.jobs import run_job
from co2.backup.status import read_status
from co2.storage.config import ConfigError


@pytest.fixture
def s3(mem_fs):
    put(mem_fs, "raw", "oco2/a.nc4", b"aaaa")
    put(mem_fs, "raw", "oco2/b.nc4", b"bbbbbb")
    put(mem_fs, "products", "xco2/m.tif", b"tif")
    return mem_fs


def create(settings, fs, run_id, **kw):
    return run_job(
        settings,
        "files",
        lambda lay, st: files.create_files_backup(settings, lay, st, fs=fs, **kw),
        run_id=run_id,
    )


def test_create_writes_run_record_status_and_releases_lock(settings, layout, s3):
    res = create(settings, s3, "20260101T000000Z")
    assert res["state"] == "ok"
    t = res["run"]["totals"]
    assert (t["listed"], t["copied"], t["skipped"], t["errors"]) == (3, 3, 0, 0)
    assert t["bytes_copied"] == 4 + 6 + 3

    run = files.get_run(layout, "20260101T000000Z")
    assert run["state"] == "ok" and [b["bucket"] for b in run["buckets"]] == ["raw", "products"]
    st = read_status(layout, "files")
    assert (st["state"], st["op"], st["progress"]) == ("ok", "create", 100.0)
    assert st["summary"]["copied"] == 3
    assert lock.holder(layout.lock_file("files")) is None


def test_second_create_is_incremental(settings, layout, s3):
    create(settings, s3, "20260101T000000Z")
    put(s3, "raw", "oco2/c.nc4", b"cc")
    res = create(settings, s3, "20260101T000001Z")
    t = res["run"]["totals"]
    assert (t["copied"], t["skipped"]) == (1, 3)
    # lịch sử: mới nhất trước
    assert [r["id"] for r in files.list_runs(layout)] == ["20260101T000001Z", "20260101T000000Z"]


def test_mirror_stats_come_from_the_index(settings, layout, s3):
    assert files.mirror_stats(layout, settings.buckets)[0] == {
        "bucket": "raw",
        "objects": 0,
        "bytes": 0,
        "last_sync": None,
    }
    create(settings, s3, "20260101T000000Z")
    stats = {s["bucket"]: s for s in files.mirror_stats(layout, settings.buckets)}
    assert (stats["raw"]["objects"], stats["raw"]["bytes"]) == (2, 10)
    assert stats["products"]["objects"] == 1 and stats["products"]["last_sync"]


def test_prune_option_removes_deleted_objects(settings, layout, s3):
    create(settings, s3, "20260101T000000Z")
    s3.rm("/raw/oco2/a.nc4")
    res = create(settings, s3, "20260101T000001Z", prune=True)
    assert res["run"]["totals"]["pruned"] == 1 and res["run"]["prune"] is True


class GoneFS(EtagMemoryFS):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.gone: set = set()  # bucket mà find() báo không tồn tại

    def find(self, path, *a, **k):
        if path in self.gone:
            raise FileNotFoundError(path)
        return super().find(path, *a, **k)


def test_unreadable_bucket_makes_run_partial_not_failed(layout, s3):
    from co2.backup.config import BackupSettings

    settings = BackupSettings(root=layout.root, buckets=("raw", "models"), workers=2)
    fs = GoneFS(skip_instance_cache=True)
    fs.gone = {"models"}
    res = create(settings, fs, "20260101T000000Z")
    assert res["state"] == "partial"
    assert "models" in res["run"]["failed_buckets"]
    assert res["run"]["totals"]["copied"] == 2  # bucket còn lại vẫn được chép
    assert read_status(layout, "files")["state"] == "partial"


def test_all_buckets_unreadable_fails_and_records_error(layout):
    from co2.backup.config import BackupSettings

    settings = BackupSettings(root=layout.root, buckets=("raw",))
    fs = GoneFS(skip_instance_cache=True)
    fs.gone = {"raw"}
    with pytest.raises(BackupError, match="Không bucket nào đọc được"):
        create(settings, fs, "20260101T000000Z")
    assert files.get_run(layout, "20260101T000000Z")["state"] == "error"
    st = read_status(layout, "files")
    assert st["state"] == "error" and "không tồn tại" in st["error"]


def test_not_enough_space_stops_before_copying(settings, layout, s3, monkeypatch):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(100, 99, 1))
    with pytest.raises(BackupError, match="Không đủ dung lượng"):
        create(settings, s3, "20260101T000000Z")
    assert not any(layout.mirror("raw").rglob("*.nc4"))  # chưa chép gì
    assert files.get_run(layout, "20260101T000000Z")["state"] == "error"


def test_busy_lock_rejects_second_run_and_keeps_status(settings, layout, s3):
    with lock.locked(layout.lock_file("files"), "files"), pytest.raises(BackupBusy):
        create(settings, s3, "20260101T000000Z")
    assert read_status(layout, "files") is None  # lần bị từ chối không ghi đè trạng thái


def test_files_lock_does_not_block_db_kind(settings, layout):
    with lock.locked(layout.lock_file("files"), "files"):
        res = run_job(settings, "db", lambda lay, st: {"state": "ok"}, run_id="20260101T000000Z")
    assert res["state"] == "ok"


def test_invalid_bucket_name_is_a_config_error(settings, s3):
    with pytest.raises(ConfigError):
        create(settings, s3, "20260101T000000Z", buckets=["../etc"])


def test_unexpected_exception_marks_status_error(settings, layout, s3):
    def boom(lay, st):
        raise RuntimeError("hỏng")

    with pytest.raises(RuntimeError):
        run_job(settings, "files", boom, run_id="20260101T000000Z")
    st = read_status(layout, "files")
    assert st["state"] == "error" and "RuntimeError: hỏng" in st["error"]
    assert lock.holder(layout.lock_file("files")) is None


# ---------------------------------------------------------------- verify + restore
def test_verify_ok_then_fails_when_mirror_loses_a_file(settings, layout, s3):
    create(settings, s3, "20260101T000000Z")

    def verify(**kw):
        return run_job(
            settings,
            "files",
            lambda lay, st: files.verify_files_backup(settings, lay, st, fs=s3, **kw),
            op="verify",
        )

    ok = verify()
    assert ok["state"] == "ok" and ok["report"]["up_to_date"]
    assert files.last_verify(layout)["ok"] is True

    (layout.mirror("raw") / "oco2/a.nc4").unlink()
    bad = verify(deep=True)
    assert bad["state"] == "error" and "raw" in bad["message"]
    assert files.last_verify(layout)["ok"] is False
    assert read_status(layout, "files")["state"] == "error"
    assert read_status(layout, "files")["op"] == "verify"


def test_restore_files_puts_back_lost_objects(settings, layout, s3):
    create(settings, s3, "20260101T000000Z")
    s3.rm("/raw/oco2/b.nc4")
    res = run_job(
        settings,
        "files",
        lambda lay, st: files.restore_files_backup(settings, lay, st, fs=s3, buckets=["raw"]),
        op="restore",
    )
    assert res["state"] == "ok"
    assert s3.cat_file("/raw/oco2/b.nc4") == b"bbbbbb"


def test_restore_reports_buckets_that_cannot_be_restored(settings, layout, mem_fs):
    # bucket chưa tồn tại, không có gương
    res = run_job(
        settings,
        "files",
        lambda lay, st: files.restore_files_backup(settings, lay, st, fs=mem_fs),
        op="restore",
    )
    assert res["state"] == "error"
    assert all("error" in b for b in res["summary"]["buckets"])
