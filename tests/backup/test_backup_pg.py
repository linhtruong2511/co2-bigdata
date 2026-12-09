"""Gọi công cụ Postgres: dựng lệnh, che mật khẩu, kiểm phiên bản (không cần Postgres thật)."""

from __future__ import annotations

import logging
import subprocess
from types import SimpleNamespace

import pytest

from co2.backup import pg as pgmod
from co2.backup.errors import BackupError
from co2.storage.config import ConfigError, PostgresSettings

PG = PostgresSettings(host="db.local", port=5433, user="co2", password="S3cret!pw", database="co2")


@pytest.mark.parametrize(
    ("text", "major"),
    [
        ("pg_dump (PostgreSQL) 15.14 (Debian 15.14-0+deb12u1)", 15),
        ("pg_dump (PostgreSQL) 17.4", 17),
        ("pg_dump (PostgreSQL) 9.6.24", 9),
        ("17.2", 17),
        ("không rõ", None),
    ],
)
def test_major_parses_pg_version_banner(text, major):
    assert pgmod._major(text) == major


@pytest.fixture
def run_spy(monkeypatch):
    """Chặn subprocess.run: ghi lại lệnh + môi trường, trả kết quả cấu hình được."""
    calls = []
    result = SimpleNamespace(returncode=0, stdout="", stderr="")

    def fake_run(cmd, **kwargs):
        calls.append(SimpleNamespace(cmd=cmd, env=kwargs.get("env") or {}))
        return result

    monkeypatch.setattr(pgmod, "tool", lambda name: name)
    monkeypatch.setattr(subprocess, "run", fake_run)
    return SimpleNamespace(calls=calls, result=result)


def test_dump_command_hides_password_and_uses_custom_format(run_spy, tmp_path):
    pgmod.dump_database(PG, "co2", tmp_path / "co2.dump")
    c = run_spy.calls[0]
    assert c.cmd[0] == "pg_dump"
    assert "--format=custom" in c.cmd and "--no-owner" in c.cmd
    assert c.cmd[c.cmd.index("-h") + 1] == "db.local"
    assert c.cmd[c.cmd.index("-p") + 1] == "5433"
    assert c.cmd[c.cmd.index("--dbname") + 1] == "co2"
    assert "S3cret!pw" not in " ".join(c.cmd)  # mật khẩu KHÔNG nằm trong dòng lệnh
    assert c.env["PGPASSWORD"] == "S3cret!pw"


def test_restore_command_targets_given_database(run_spy, tmp_path):
    pgmod.restore_database(PG, "co2_khoiphuc", tmp_path / "co2.dump")
    c = run_spy.calls[0]
    assert c.cmd[0] == "pg_restore" and "--exit-on-error" in c.cmd
    assert c.cmd[c.cmd.index("--dbname") + 1] == "co2_khoiphuc"
    assert c.cmd[-1].endswith("co2.dump")
    assert "S3cret!pw" not in " ".join(c.cmd)


def test_failed_tool_raises_with_stderr_tail_but_no_password(run_spy, tmp_path):
    run_spy.result.returncode = 1
    run_spy.result.stderr = "\n".join(f"dòng {i}" for i in range(30)) + "\npg_dump: lỗi kết nối"
    with pytest.raises(BackupError) as exc:
        pgmod.dump_database(PG, "co2", tmp_path / "x.dump")
    msg = str(exc.value)
    assert "pg_dump co2 lỗi (mã 1)" in msg and "lỗi kết nối" in msg
    assert "dòng 0" not in msg  # chỉ giữ phần đuôi
    assert "S3cret!pw" not in msg


@pytest.mark.parametrize("name", ["co2; DROP DATABASE x", "../etc", "", "a b", "x" * 70])
def test_database_names_are_validated_before_running_anything(run_spy, tmp_path, name):
    with pytest.raises(ConfigError):
        pgmod.dump_database(PG, name, tmp_path / "x.dump")
    with pytest.raises(ConfigError):
        pgmod.create_database(PG, name)
    with pytest.raises(ConfigError):
        pgmod.drop_database(PG, name)
    assert run_spy.calls == []


def test_missing_tool_message_is_actionable(monkeypatch):
    monkeypatch.setattr(pgmod.shutil, "which", lambda name: None)
    with pytest.raises(BackupError, match="Không tìm thấy 'pg_dump'"):
        pgmod.tool("pg_dump")


def test_check_client_rejects_older_and_warns_on_newer(monkeypatch, caplog):
    monkeypatch.setattr(pgmod, "server_version", lambda pg: (15, "15.13"))

    monkeypatch.setattr(pgmod, "client_version", lambda b="pg_dump": "pg_dump (PostgreSQL) 14.2")
    with pytest.raises(BackupError, match="cũ hơn server"):
        pgmod.check_client(PG)

    monkeypatch.setattr(pgmod, "client_version", lambda b="pg_dump": "pg_dump (PostgreSQL) 15.14")
    assert pgmod.check_client(PG) == (15, "15.13")

    monkeypatch.setattr(pgmod, "client_version", lambda b="pg_dump": "pg_dump (PostgreSQL) 17.4")
    with caplog.at_level(logging.WARNING):
        assert pgmod.check_client(PG) == (15, "15.13")
    assert "mới hơn server" in caplog.text


def test_pg_env_does_not_mutate_process_environment(monkeypatch):
    monkeypatch.delenv("PGPASSWORD", raising=False)
    env = pgmod.pg_env(PG)
    assert env["PGPASSWORD"] == "S3cret!pw" and env["PGCONNECT_TIMEOUT"] == "10"
    import os

    assert "PGPASSWORD" not in os.environ
