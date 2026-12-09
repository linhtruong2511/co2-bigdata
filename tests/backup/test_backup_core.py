"""Cấu hình, bố cục, khóa, trạng thái của co2.backup (không cần Postgres/S3)."""

from __future__ import annotations

import json
import os
import socket
import time

import pytest

from co2.backup import lock
from co2.backup.config import BackupSettings
from co2.backup.errors import BackupBusy, BackupError
from co2.backup.layout import Layout, check_id, new_id
from co2.backup.status import StatusWriter, current_job, read_status
from co2.storage.config import ConfigError


# ---------------------------------------------------------------- cấu hình
def test_settings_requires_backup_dir():
    with pytest.raises(ConfigError, match="BACKUP_DIR"):
        BackupSettings.from_env({})


def test_settings_defaults_and_overrides(tmp_path):
    s = BackupSettings.from_env({"BACKUP_DIR": str(tmp_path)})
    assert (s.keep, s.workers) == (7, 8)
    assert s.buckets == ("raw", "processed", "products", "models")  # không có tmp
    assert s.databases == ("co2", "airflow", "mlflow")

    s = BackupSettings.from_env(
        {
            "BACKUP_DIR": str(tmp_path),
            "BACKUP_KEEP": "3",
            "BACKUP_BUCKETS": "raw, products,raw",
            "BACKUP_DATABASES": "co2",
            "BACKUP_WORKERS": "2",
        }
    )
    assert (s.keep, s.workers) == (3, 2)
    assert s.buckets == ("raw", "products")  # bỏ trùng, giữ thứ tự
    assert s.databases == ("co2",)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("BACKUP_KEEP", "0"),
        ("BACKUP_KEEP", "abc"),
        ("BACKUP_WORKERS", "-1"),
        ("BACKUP_BUCKETS", "../etc"),
        ("BACKUP_BUCKETS", "Raw"),
        ("BACKUP_DATABASES", "co2; DROP"),
    ],
)
def test_settings_rejects_bad_values(tmp_path, name, value):
    with pytest.raises(ConfigError):
        BackupSettings.from_env({"BACKUP_DIR": str(tmp_path), name: value})


# ---------------------------------------------------------------- bố cục
def test_new_id_sorts_by_time_and_is_valid():
    a, b = new_id(), new_id()
    assert check_id(a) == a
    assert a <= b


@pytest.mark.parametrize("bad", ["../x", "2026", "20260101T000000", "20260101T000000Z/..", ""])
def test_check_id_rejects_path_tricks(bad):
    with pytest.raises(BackupError):
        check_id(bad)


def test_layout_paths_stay_under_root(tmp_path):
    lay = Layout(tmp_path)
    assert lay.db_partial("20260101T000000Z").name == "20260101T000000Z.partial"
    for p in (lay.db_snapshot("20260101T000000Z"), lay.status_file("db"), lay.lock_file("files")):
        assert tmp_path in p.parents
    with pytest.raises(BackupError):
        lay.status_file("khac")


def test_layout_ensure_reports_unwritable_root(tmp_path):
    blocker = tmp_path / "tep"
    blocker.write_text("x")
    with pytest.raises(BackupError, match="Không tạo được thư mục backup"):
        Layout(blocker / "con").ensure()


# ---------------------------------------------------------------- khóa
def test_lock_excludes_second_holder_and_releases(layout):
    path = layout.lock_file("db")
    with lock.locked(path, "db"):
        assert lock.holder(path)["pid"] == os.getpid()
        with pytest.raises(BackupBusy) as exc, lock.locked(path, "db"):
            pass
        assert exc.value.kind == "db"
    assert not path.exists()
    assert lock.holder(path) is None


def test_lock_kinds_are_independent(layout):
    with lock.locked(layout.lock_file("db"), "db"), lock.locked(layout.lock_file("files"), "files"):
        pass


def test_lock_released_even_on_error(layout):
    path = layout.lock_file("db")
    with pytest.raises(RuntimeError), lock.locked(path, "db"):
        raise RuntimeError("boom")
    assert not path.exists()


def test_stale_lock_of_dead_pid_is_taken_over(layout):
    path = layout.lock_file("db")
    # pid rất lớn, không tồn tại, cùng hostname
    path.write_text(json.dumps({"pid": 2**22 - 3, "host": socket.gethostname()}))
    assert lock.holder(path) is None
    with lock.locked(path, "db"):
        assert lock.holder(path)["pid"] == os.getpid()


def test_old_heartbeat_makes_foreign_lock_stale(layout):
    path = layout.lock_file("db")
    path.write_text(json.dumps({"pid": os.getpid(), "host": "may-khac"}))
    assert lock.holder(path, stale_after=300) == {"pid": os.getpid(), "host": "may-khac"}
    old = time.time() - 1000
    os.utime(path, (old, old))
    assert lock.holder(path, stale_after=300) is None


def test_lock_heartbeat_refreshes_mtime(layout):
    path = layout.lock_file("db")
    with lock.locked(path, "db", heartbeat=0.05):
        old = time.time() - 1000
        os.utime(path, (old, old))
        time.sleep(0.3)
        assert time.time() - path.stat().st_mtime < 5


# ---------------------------------------------------------------- trạng thái
def test_status_roundtrip_and_finish(layout):
    w = StatusWriter(layout, "db", "20260101T000000Z", op="create", trigger="api", min_interval=0)
    w.start()
    w.update("dump", "pg_dump co2", 150)  # bị kẹp về 100
    s = read_status(layout, "db")
    assert (s["state"], s["phase"], s["progress"], s["trigger"]) == (
        "running",
        "dump",
        100.0,
        "api",
    )
    w.finish("ok", "xong", summary={"id": "x"})
    s = read_status(layout, "db")
    assert (s["state"], s["progress"], s["summary"]) == ("ok", 100.0, {"id": "x"})
    assert s["finished_at"]


def test_status_error_keeps_progress(layout):
    w = StatusWriter(layout, "files", "20260101T000000Z", min_interval=0)
    w.start()
    w.update("chép", progress=40)
    w.finish("error", "hỏng", error="boom")
    s = read_status(layout, "files")
    assert (s["state"], s["progress"], s["error"]) == ("error", 40.0, "boom")


def test_read_status_missing_returns_none(layout):
    assert read_status(layout, "db") is None
    assert current_job(layout, "db") is None


def test_running_status_without_lock_reports_interrupted(layout):
    w = StatusWriter(layout, "db", "20260101T000000Z", min_interval=0)
    w.start()  # ghi "running" nhưng không ai giữ khóa
    assert current_job(layout, "db")["state"] == "interrupted"
    with lock.locked(layout.lock_file("db"), "db"):
        assert current_job(layout, "db")["state"] == "running"


def test_status_update_is_throttled(layout):
    w = StatusWriter(layout, "files", "20260101T000000Z", min_interval=60)
    w.start()
    w.update("chép", "lần 1", 10)  # bị giãn: chưa ghi
    assert read_status(layout, "files")["message"] == ""
    w.update("chép", "lần 2", 20, force=True)
    assert read_status(layout, "files")["message"] == "lần 2"
