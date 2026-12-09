"""Backup DB: snapshot, retention, verify (diễn tập khôi phục), restore, với Postgres giả (không cần Docker)."""

from __future__ import annotations

import json

import pytest

from co2.backup import db as dbmod
from co2.backup import lock
from co2.backup import pg as pgmod
from co2.backup.errors import BackupBusy, BackupError
from co2.backup.jobs import run_job
from co2.backup.status import read_status
from co2.storage.config import PostgresSettings

PG = PostgresSettings(host="h", port=1, user="u", password="pw", database="co2")
COUNTS = {"raw_files": 100, "processing_runs": 50, "products": 0, "stations": 120, "users": 1}


class FakePg:
    """Thay các hàm của `co2.backup.pg`; ghi lại thao tác để test kiểm."""

    def __init__(self, monkeypatch, existing=("co2", "airflow", "postgres")):
        self.existing = set(existing)
        self.counts = dict(COUNTS)
        self.restored_counts = dict(COUNTS)  # số dòng "đọc được" sau khi khôi phục
        self.postgis = True
        self.created, self.dropped, self.restored = [], [], []
        self.fail_dump_of: str | None = None
        self.fail_restore = False
        self.dump_bytes = b"PGDMP-gia"
        monkeypatch.setattr(pgmod, "check_client", lambda pg: (15, "15.13"))
        monkeypatch.setattr(
            pgmod, "client_version", lambda b="pg_dump": "pg_dump (PostgreSQL) 15.14"
        )
        monkeypatch.setattr(pgmod, "list_databases", lambda pg: set(self.existing))
        monkeypatch.setattr(pgmod, "table_counts", self._counts)
        monkeypatch.setattr(pgmod, "dump_database", self._dump)
        monkeypatch.setattr(pgmod, "create_database", self._create)
        monkeypatch.setattr(pgmod, "drop_database", self._drop)
        monkeypatch.setattr(pgmod, "restore_database", self._restore)
        monkeypatch.setattr(pgmod, "has_extension", lambda pg, db, ext: self.postgis)

    def _counts(self, pg, dbname, tables=pgmod.COUNTED_TABLES):
        return dict(self.restored_counts if dbname.startswith("verify_") else self.counts)

    def _dump(self, pg, dbname, out):
        if dbname == self.fail_dump_of:
            out.write_bytes(b"nua chung")
            raise BackupError(f"pg_dump {dbname} lỗi (mã 1)")
        out.write_bytes(self.dump_bytes + dbname.encode())

    def _create(self, pg, name):
        self.created.append(name)
        self.existing.add(name)

    def _drop(self, pg, name):
        self.dropped.append(name)
        self.existing.discard(name)

    def _restore(self, pg, dbname, dump):
        if self.fail_restore:
            raise BackupError(f"pg_restore {dbname} lỗi (mã 1)")
        self.restored.append((dbname, dump.name))


@pytest.fixture
def fake(monkeypatch):
    return FakePg(monkeypatch)


def make(settings, run_id, **kw):
    return run_job(
        settings,
        "db",
        lambda lay, st: dbmod.create_db_backup(settings, PG, lay, st, **kw),
        run_id=run_id,
    )


def verify(settings, snapshot=None, **kw):
    return run_job(
        settings,
        "db",
        lambda lay, st: dbmod.verify_db_backup(settings, PG, lay, st, snapshot_id=snapshot, **kw),
        op="verify",
    )


def restore(settings, **kw):
    return run_job(
        settings, "db", lambda lay, st: dbmod.restore_db(settings, PG, lay, st, **kw), op="restore"
    )


# ---------------------------------------------------------------- tạo
def test_create_writes_dumps_manifest_and_no_partial(settings, layout, fake):
    res = make(settings, "20260101T000000Z", trigger="api")
    m = res["manifest"]
    assert res["state"] == "ok"
    assert [e["name"] for e in m["databases"]] == ["co2", "airflow"]
    assert m["skipped"] == ["mlflow"]  # mlflow chưa tồn tại: bỏ qua, ghi vào manifest
    assert (m["server_version"], m["trigger"]) == ("15.13", "api")
    snap = layout.db_snapshot("20260101T000000Z")
    assert (snap / "co2.dump").read_bytes() == fake.dump_bytes + b"co2"
    assert json.loads((snap / "manifest.json").read_text(encoding="utf-8"))["id"] == m["id"]
    assert not list(layout.db_root.glob("*.partial"))

    e = m["databases"][0]
    assert e["size_bytes"] == (snap / "co2.dump").stat().st_size
    assert e["sha256"] == dbmod.sha256_file(snap / "co2.dump")
    assert m["total_bytes"] == sum(x["size_bytes"] for x in m["databases"])
    st = read_status(layout, "db")
    assert (st["state"], st["summary"]["id"]) == ("ok", "20260101T000000Z")


def test_manifest_row_range_covers_writes_during_dump(settings, layout, fake, monkeypatch):
    seq = iter([{**COUNTS, "raw_files": 100}, {**COUNTS, "raw_files": 103}])  # trước, sau
    monkeypatch.setattr(pgmod, "table_counts", lambda pg, db, tables=(): next(seq))
    m = make(settings, "20260101T000000Z", databases=("co2",))["manifest"]
    assert m["rows"]["raw_files"] == [100, 103]
    assert m["rows"]["products"] == [0, 0]


def test_requesting_only_missing_databases_is_an_error(settings, layout, fake):
    with pytest.raises(BackupError, match="Không có CSDL nào để sao lưu"):
        make(settings, "20260101T000000Z", databases=("mlflow",))
    assert read_status(layout, "db")["state"] == "error"


def test_failed_dump_leaves_no_snapshot_and_keeps_old_ones(settings, layout, fake):
    make(settings, "20260101T000000Z")
    fake.fail_dump_of = "airflow"
    with pytest.raises(BackupError, match="pg_dump airflow"):
        make(settings, "20260101T000001Z")
    assert [m["id"] for m in dbmod.list_db_backups(layout)] == ["20260101T000000Z"]
    assert not list(layout.db_root.glob("*.partial"))


def test_stale_partial_from_killed_run_is_cleaned_next_time(settings, layout, fake):
    old = layout.db_partial("20251231T000000Z")
    old.mkdir(parents=True)
    (old / "co2.dump").write_bytes(b"dang do")
    make(settings, "20260101T000000Z")
    assert not old.exists()


def test_retention_keeps_newest_n_and_runs_after_success(settings, layout, fake):
    for i in range(3):  # settings.keep == 2
        res = make(settings, f"2026010{i + 1}T000000Z")
    assert res["summary"]["removed"] == ["20260101T000000Z"]
    assert [m["id"] for m in dbmod.list_db_backups(layout)] == [
        "20260103T000000Z",
        "20260102T000000Z",
    ]


def test_failed_run_does_not_trigger_retention(settings, layout, fake):
    make(settings, "20260101T000000Z")
    make(settings, "20260102T000000Z")
    fake.fail_dump_of = "co2"
    with pytest.raises(BackupError):
        make(settings, "20260103T000000Z")
    assert len(dbmod.list_db_backups(layout)) == 2  # không xóa gì vì lần mới thất bại


def test_keep_zero_means_unlimited(settings, layout, fake):
    for i in range(4):
        make(settings, f"2026010{i + 1}T000000Z", keep=0)
    assert len(dbmod.list_db_backups(layout)) == 4


def test_list_ignores_partial_foreign_dirs_and_missing_manifest(settings, layout, fake):
    make(settings, "20260101T000000Z")
    layout.db_partial("20260102T000000Z").mkdir()
    (layout.db_root / "linh-tinh").mkdir()
    (layout.db_root / "20260103T000000Z").mkdir()  # có thư mục nhưng chưa có manifest
    assert [m["id"] for m in dbmod.list_db_backups(layout)] == ["20260101T000000Z"]
    assert dbmod.get_db_backup(layout, "20260102T000000Z") is None


def test_db_and_files_runs_do_not_block_each_other(settings, layout, fake):
    with lock.locked(layout.lock_file("files"), "files"):
        assert make(settings, "20260101T000000Z")["state"] == "ok"
    with lock.locked(layout.lock_file("db"), "db"), pytest.raises(BackupBusy):
        make(settings, "20260102T000000Z")


# ---------------------------------------------------------------- verify (diễn tập khôi phục)
def test_verify_restore_drill_ok_and_drops_temp_databases(settings, layout, fake):
    make(settings, "20260101T000000Z")
    res = verify(settings)
    assert res["state"] == "ok"
    names = [t for t, _ in fake.restored]
    assert len(names) == 2 and all(n.startswith("verify_") for n in names)
    assert sorted(fake.dropped) == sorted(names)  # CSDL tạm đều bị xóa
    assert "verify_co2" in names[0] and "verify_airflow" in names[1]
    co2 = res["report"]["databases"][0]
    assert co2["ok"] and co2["postgis"] is True and co2["rows"]["raw_files"]["ok"]
    # kết quả được ghi vào snapshot và hiện trong danh sách
    assert dbmod.list_db_backups(layout)[0]["verify"]["ok"] is True
    assert read_status(layout, "db")["op"] == "verify"


def test_verify_picks_latest_or_given_snapshot(settings, layout, fake):
    make(settings, "20260101T000000Z")
    make(settings, "20260102T000000Z")
    assert verify(settings, None, restore=False)["summary"]["id"] == "20260102T000000Z"
    assert (
        verify(settings, "20260101T000000Z", restore=False)["summary"]["id"] == "20260101T000000Z"
    )
    with pytest.raises(BackupError, match="Không có snapshot DB 20250101T000000Z"):
        verify(settings, "20250101T000000Z")


def test_verify_without_restore_only_checks_sha(settings, layout, fake):
    make(settings, "20260101T000000Z")
    res = verify(settings, restore=False)
    assert res["state"] == "ok" and fake.restored == [] and fake.dropped == []
    assert res["report"]["restore_drill"] is False


def test_verify_detects_tampered_dump_without_restoring_it(settings, layout, fake):
    make(settings, "20260101T000000Z")
    (layout.db_snapshot("20260101T000000Z") / "co2.dump").write_bytes(b"BI-SUA-NOI-DUNG-KHAC")
    res = verify(settings)
    assert res["state"] == "error" and "co2" in res["message"]
    co2 = res["report"]["databases"][0]
    assert co2["checksum_ok"] is False and co2["restored"] is None
    assert [t for t, _ in fake.restored if "co2" in t] == []  # dump hỏng không được khôi phục thử
    assert read_status(layout, "db")["state"] == "error"


def test_verify_detects_missing_dump_file(settings, layout, fake):
    make(settings, "20260101T000000Z")
    (layout.db_snapshot("20260101T000000Z") / "airflow.dump").unlink()
    res = verify(settings, restore=False)
    assert res["state"] == "error"
    assert res["report"]["databases"][1]["error"] == "thiếu tệp dump"


def test_verify_fails_when_row_counts_are_outside_manifest_range(settings, layout, fake):
    make(settings, "20260101T000000Z")
    fake.restored_counts["raw_files"] = 7  # khôi phục thiếu dòng
    res = verify(settings)
    assert res["state"] == "error"
    rf = res["report"]["databases"][0]["rows"]["raw_files"]
    assert rf == {"restored": 7, "expected": [100, 100], "ok": False}
    assert len(fake.dropped) == 2  # CSDL tạm vẫn được xóa khi kiểm tra thất bại


def test_verify_fails_without_postgis_in_restored_co2(settings, layout, fake):
    make(settings, "20260101T000000Z")
    fake.postgis = False
    res = verify(settings)
    assert res["state"] == "error" and res["report"]["databases"][0]["postgis"] is False


def test_verify_restore_error_is_reported_and_temp_db_dropped(settings, layout, fake):
    make(settings, "20260101T000000Z")
    fake.fail_restore = True
    res = verify(settings)
    assert res["state"] == "error"
    assert res["report"]["databases"][0]["restored"] is False
    assert "pg_restore" in res["report"]["databases"][0]["error"]
    assert len(fake.dropped) == 2


def test_verify_without_any_snapshot(settings, layout, fake):
    with pytest.raises(BackupError, match="Chưa có snapshot DB nào"):
        verify(settings)


# ---------------------------------------------------------------- restore
def test_restore_into_new_database(settings, layout, fake):
    make(settings, "20260101T000000Z")
    res = restore(settings, snapshot_id="20260101T000000Z", database="co2", target="co2_khoiphuc")
    assert res["state"] == "ok" and res["summary"]["replaced"] is False
    assert fake.created == ["co2_khoiphuc"] and fake.dropped == []
    assert fake.restored == [("co2_khoiphuc", "co2.dump")]


def test_restore_refuses_existing_target_without_replace(settings, layout, fake):
    make(settings, "20260101T000000Z")
    with pytest.raises(BackupError, match="đã tồn tại.*--replace"):
        restore(settings, snapshot_id="20260101T000000Z", database="co2", target="co2")
    assert fake.created == fake.dropped == fake.restored == []  # chưa đụng gì


def test_restore_replace_drops_then_recreates(settings, layout, fake):
    make(settings, "20260101T000000Z")
    res = restore(
        settings, snapshot_id="20260101T000000Z", database="co2", target="co2", replace=True
    )
    assert res["summary"]["replaced"] is True
    assert fake.dropped == ["co2"] and fake.created == ["co2"]
    assert fake.restored == [("co2", "co2.dump")]


def test_restore_refuses_maintenance_database(settings, layout, fake):
    make(settings, "20260101T000000Z")
    with pytest.raises(BackupError, match="CSDL hệ thống"):
        restore(
            settings,
            snapshot_id="20260101T000000Z",
            database="co2",
            target="postgres",
            replace=True,
        )


def test_restore_checks_sha_before_touching_anything(settings, layout, fake):
    make(settings, "20260101T000000Z")
    (layout.db_snapshot("20260101T000000Z") / "co2.dump").write_bytes(b"hong")
    with pytest.raises(BackupError, match="thiếu hoặc hỏng"):
        restore(
            settings, snapshot_id="20260101T000000Z", database="co2", target="co2", replace=True
        )
    assert fake.dropped == []  # KHÔNG xóa CSDL đích vì dump hỏng


def test_restore_unknown_snapshot_or_database(settings, layout, fake):
    make(settings, "20260101T000000Z")
    with pytest.raises(BackupError, match="Không có snapshot DB"):
        restore(settings, snapshot_id="20250101T000000Z", database="co2", target="x")
    with pytest.raises(BackupError, match="không có CSDL 'mlflow' \\(có: co2, airflow\\)"):
        restore(settings, snapshot_id="20260101T000000Z", database="mlflow", target="x")


def test_failed_restore_drops_fresh_target_but_not_a_replaced_one(settings, layout, fake):
    make(settings, "20260101T000000Z")
    fake.fail_restore = True
    with pytest.raises(BackupError):
        restore(settings, snapshot_id="20260101T000000Z", database="co2", target="moi")
    assert fake.dropped == ["moi"]  # CSDL mới do ta tạo thì dọn đi

    fake.dropped.clear()
    with pytest.raises(BackupError):
        restore(
            settings, snapshot_id="20260101T000000Z", database="co2", target="co2", replace=True
        )
    assert fake.dropped == ["co2"]  # chỉ lần xóa trước khi khôi phục; CSDL dở giữ lại để điều tra
