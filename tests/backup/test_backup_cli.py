"""CLI `python -m co2.backup`: mã thoát, xác nhận --yes, tham số nội bộ của API."""

from __future__ import annotations

import json

import pytest
from tests.backup.conftest import put
from tests.backup.test_backup_db import FakePg
from tests.backup.test_backup_files import GoneFS

from co2.backup import __main__ as cli
from co2.backup import files as filesmod
from co2.backup import lock
from co2.backup.jobs import EXIT_BUSY, EXIT_FAILED, EXIT_OK, EXIT_USAGE
from co2.backup.layout import Layout
from co2.backup.status import read_status


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("BACKUP_KEEP", "BACKUP_BUCKETS", "BACKUP_DATABASES", "BACKUP_WORKERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.setenv("BACKUP_BUCKETS", "raw")
    monkeypatch.setenv("POSTGRES_USER", "u")
    monkeypatch.setenv("POSTGRES_PASSWORD", "pw")
    monkeypatch.setenv("S3_ACCESS_KEY", "k")
    monkeypatch.setenv("S3_SECRET_KEY", "s")
    return Layout(tmp_path / "bk")


@pytest.fixture
def s3(mem_fs, monkeypatch):
    put(mem_fs, "raw", "a.nc", b"aaaa")
    monkeypatch.setattr(filesmod, "_fs", lambda fs: fs or mem_fs)
    return mem_fs


def run(*argv):
    return cli.main(["--env-file", "khong-co.env", *argv])


def test_missing_backup_dir_is_a_usage_error(monkeypatch, capsys):
    monkeypatch.delenv("BACKUP_DIR", raising=False)
    assert run("files", "list") == EXIT_USAGE
    assert "BACKUP_DIR" in capsys.readouterr().err


def test_dir_option_replaces_env(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("BACKUP_DIR", raising=False)
    assert run("--dir", str(tmp_path / "x"), "db", "list") == EXIT_OK
    assert "Chưa có snapshot DB nào" in capsys.readouterr().out


def test_unknown_command_and_missing_required_args_exit_2():
    with pytest.raises(SystemExit) as e:
        run("db", "restore", "--snapshot", "20260101T000000Z")  # thiếu --database, --target
    assert e.value.code == 2


def test_files_create_then_list_json(env, s3, capsys):
    assert run("files", "create") == EXIT_OK
    out = capsys.readouterr().out
    assert "Chép 1 object" in out and "raw" in out
    assert run("files", "list", "--json") == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["mirror"][0]["bucket"] == "raw" and data["mirror"][0]["objects"] == 1
    assert len(data["runs"]) == 1


def test_api_hidden_args_set_trigger_and_run_id(env, s3):
    assert run("files", "create", "--trigger", "api", "--run-id", "20260101T000000Z") == EXIT_OK
    st = read_status(env, "files")
    assert (st["id"], st["trigger"]) == ("20260101T000000Z", "api")
    assert filesmod.get_run(env, "20260101T000000Z")["trigger"] == "api"


def test_busy_exits_3_without_touching_status(env, s3):
    env.ensure()
    with lock.locked(env.lock_file("files"), "files"):
        assert run("files", "create") == EXIT_BUSY
    assert read_status(env, "files") is None


def test_partial_run_exits_1(env, monkeypatch):
    monkeypatch.setenv("BACKUP_BUCKETS", "raw,models")
    fs = GoneFS(skip_instance_cache=True)
    fs.gone = {"models"}
    put(fs, "raw", "a.nc", b"aaaa")
    monkeypatch.setattr(filesmod, "_fs", lambda f: f or fs)
    assert run("files", "create") == EXIT_FAILED


def test_restore_commands_require_yes(env, s3, capsys):
    put(s3, "raw", "giu-lai.nc", b"k")  # S3 thật giữ bucket rỗng; filesystem bộ nhớ thì không
    assert run("files", "create") == EXIT_OK
    s3.rm("/raw/a.nc")
    assert run("files", "restore") == EXIT_USAGE
    assert "--yes" in capsys.readouterr().err
    assert not s3.exists("/raw/a.nc")  # chưa làm gì
    assert run("files", "restore", "--yes") == EXIT_OK
    assert s3.cat_file("/raw/a.nc") == b"aaaa"

    assert (
        run("db", "restore", "--snapshot", "20260101T000000Z", "--database", "co2", "--target", "x")
        == EXIT_USAGE
    )
    assert "--yes" in capsys.readouterr().err


def test_db_create_list_verify_flow(env, monkeypatch, capsys):
    fake = FakePg(monkeypatch)
    assert run("db", "create", "--database", "co2") == EXIT_OK
    assert "Đã tạo snapshot" in capsys.readouterr().out
    assert run("db", "list") == EXIT_OK
    assert "co2" in capsys.readouterr().out
    assert run("db", "verify") == EXIT_OK
    assert "[ok] co2" in capsys.readouterr().out
    assert fake.dropped  # CSDL tạm đã dọn

    snap = next(p for p in env.db_root.iterdir() if p.is_dir())
    (snap / "co2.dump").write_bytes(b"hong")
    assert run("db", "verify") == EXIT_FAILED
    assert "SHA-256 SAI" in capsys.readouterr().out


def test_db_restore_with_yes(env, monkeypatch, capsys):
    fake = FakePg(monkeypatch)
    assert run("db", "create", "--database", "co2") == EXIT_OK
    sid = next(p.name for p in env.db_root.iterdir() if p.is_dir())
    assert (
        run("db", "restore", "--snapshot", sid, "--database", "co2", "--target", "co2_kp", "--yes")
        == EXIT_OK
    )
    assert fake.restored == [("co2_kp", "co2.dump")]
    # đích đã tồn tại mà không --replace: lỗi, mã 1
    assert (
        run("db", "restore", "--snapshot", sid, "--database", "co2", "--target", "co2_kp", "--yes")
        == EXIT_FAILED
    )
    assert "--replace" in capsys.readouterr().err


def test_all_runs_db_then_files(env, s3, monkeypatch, capsys):
    FakePg(monkeypatch)
    assert run("all") == EXIT_OK
    out = capsys.readouterr().out
    assert out.index("== backup db ==") < out.index("== backup files ==")
    assert any(env.db_root.iterdir()) and filesmod.list_runs(env)


def test_all_continues_to_files_when_db_fails(env, s3, monkeypatch, capsys):
    fake = FakePg(monkeypatch)
    fake.fail_dump_of = "co2"
    assert run("all") == EXIT_FAILED
    cap = capsys.readouterr()
    assert "pg_dump co2" in cap.err
    assert filesmod.list_runs(env)  # backup file vẫn chạy
