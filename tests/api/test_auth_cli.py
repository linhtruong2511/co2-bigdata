"""U2a.5: `python -m co2.api create-user` – các nhánh không cần Postgres (bước ghi DB được kiểm ở
`test_auth_flow.py` qua cùng hàm `users.create`)."""

import getpass

import pytest

from co2.api import __main__ as cli


def _answers(monkeypatch, *passwords):
    it = iter(passwords)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": next(it))


def _forbid_db(monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("không được đụng DB khi đầu vào sai")

    monkeypatch.setattr(cli, "_create_user", boom)


def test_password_is_not_accepted_as_an_argument(capsys):
    with pytest.raises(SystemExit):
        cli.main(["create-user", "--username", "alice", "--password", "x"])
    assert "unrecognized arguments" in capsys.readouterr().err


def test_username_is_required():
    with pytest.raises(SystemExit):
        cli.main(["create-user"])


def test_mismatched_confirmation(monkeypatch, capsys):
    _forbid_db(monkeypatch)
    _answers(monkeypatch, "mat-khau-hop-le-1", "mat-khau-khac-nhau")
    assert cli.main(["create-user", "--username", "alice", "--env-file", "/nonexistent"]) == 1
    assert "không khớp" in capsys.readouterr().err


def test_weak_password(monkeypatch, capsys):
    _forbid_db(monkeypatch)
    _answers(monkeypatch, "ngan", "ngan")
    assert cli.main(["create-user", "--username", "alice", "--env-file", "/nonexistent"]) == 1
    assert "ít nhất" in capsys.readouterr().err


def test_invalid_username(monkeypatch, capsys):
    _forbid_db(monkeypatch)
    assert cli.main(["create-user", "--username", "a b", "--env-file", "/nonexistent"]) == 1
    assert "Tên đăng nhập" in capsys.readouterr().err


def test_success_passes_normalized_name_and_password(monkeypatch, capsys):
    seen = {}

    async def fake(username, password):
        seen.update(username=username, password=password)
        return username

    monkeypatch.setattr(cli, "_create_user", fake)
    _answers(monkeypatch, "mat-khau-hop-le-1", "mat-khau-hop-le-1")
    assert cli.main(["create-user", "--username", " Alice ", "--env-file", "/nonexistent"]) == 0
    assert seen == {"username": "alice", "password": "mat-khau-hop-le-1"}
    assert "alice" in capsys.readouterr().out


def test_duplicate_user_message(monkeypatch, capsys):
    from co2.api import users

    async def dup(username, password):
        raise users.UserExists(username)

    monkeypatch.setattr(cli, "_create_user", dup)
    _answers(monkeypatch, "mat-khau-hop-le-1", "mat-khau-hop-le-1")
    assert cli.main(["create-user", "--username", "alice", "--env-file", "/nonexistent"]) == 1
    assert "đã tồn tại" in capsys.readouterr().err


# ---------------------------------------------------------------- reset-password
def _forbid_reset_db(monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("không được đụng DB khi đầu vào sai")

    monkeypatch.setattr(cli, "_reset_password", boom)


def test_reset_password_does_not_accept_a_password_argument(capsys):
    with pytest.raises(SystemExit):
        cli.main(["reset-password", "--username", "alice", "--password", "x"])
    assert "unrecognized arguments" in capsys.readouterr().err


def test_reset_password_requires_username():
    with pytest.raises(SystemExit):
        cli.main(["reset-password"])


def test_reset_password_mismatch_and_weak(monkeypatch, capsys):
    _forbid_reset_db(monkeypatch)
    _answers(monkeypatch, "mat-khau-hop-le-1", "mat-khau-khac-nhau")
    assert cli.main(["reset-password", "--username", "alice", "--env-file", "/nonexistent"]) == 1
    assert "không khớp" in capsys.readouterr().err
    _answers(monkeypatch, "ngan", "ngan")
    assert cli.main(["reset-password", "--username", "alice", "--env-file", "/nonexistent"]) == 1
    assert "ít nhất" in capsys.readouterr().err


def test_reset_password_invalid_username(monkeypatch, capsys):
    _forbid_reset_db(monkeypatch)
    assert cli.main(["reset-password", "--username", "a b", "--env-file", "/nonexistent"]) == 1
    assert "Tên đăng nhập" in capsys.readouterr().err


def test_reset_password_success_passes_normalized_name(monkeypatch, capsys):
    seen = {}

    async def fake(username, password):
        seen.update(username=username, password=password)
        return True

    monkeypatch.setattr(cli, "_reset_password", fake)
    _answers(monkeypatch, "mat-khau-moi-hop-le", "mat-khau-moi-hop-le")
    assert cli.main(["reset-password", "--username", " Alice ", "--env-file", "/nonexistent"]) == 0
    assert seen == {"username": "alice", "password": "mat-khau-moi-hop-le"}
    assert "alice" in capsys.readouterr().out


def test_reset_password_unknown_user(monkeypatch, capsys):
    async def missing(username, password):
        return False

    monkeypatch.setattr(cli, "_reset_password", missing)
    _answers(monkeypatch, "mat-khau-moi-hop-le", "mat-khau-moi-hop-le")
    assert cli.main(["reset-password", "--username", "ghost", "--env-file", "/nonexistent"]) == 1
    assert "không có người dùng" in capsys.readouterr().err


# ---------------------------------------------------------------- create-user --password-stdin
def _stdin(monkeypatch, text):
    import io
    import sys

    monkeypatch.setattr(sys, "stdin", io.StringIO(text))


def _forbid_prompt(monkeypatch):
    def boom(prompt=""):
        raise AssertionError("không được hỏi prompt khi dùng --password-stdin")

    monkeypatch.setattr(getpass, "getpass", boom)


def test_password_stdin_reads_one_line_without_prompt(monkeypatch, capsys):
    seen = {}

    async def fake(username, password):
        seen.update(username=username, password=password)
        return username

    monkeypatch.setattr(cli, "_create_user", fake)
    _forbid_prompt(monkeypatch)
    _stdin(monkeypatch, "mat-khau-hop-le-1\r\ndong-thua\n")
    argv = ["create-user", "--username", "Alice", "--password-stdin", "--env-file", "/nonexistent"]
    assert cli.main(argv) == 0
    assert seen == {"username": "alice", "password": "mat-khau-hop-le-1"}
    captured = capsys.readouterr()
    assert "mat-khau-hop-le-1" not in captured.out + captured.err


def test_password_stdin_keeps_inner_and_trailing_spaces(monkeypatch):
    seen = {}

    async def fake(username, password):
        seen["password"] = password
        return username

    monkeypatch.setattr(cli, "_create_user", fake)
    _stdin(monkeypatch, " mat khau co dau cach \n")
    argv = ["create-user", "--username", "alice", "--password-stdin", "--env-file", "/nonexistent"]
    assert cli.main(argv) == 0
    assert seen["password"] == " mat khau co dau cach "


def test_password_stdin_rejects_weak_password(monkeypatch, capsys):
    _forbid_db(monkeypatch)
    _stdin(monkeypatch, "ngan\n")
    argv = ["create-user", "--username", "alice", "--password-stdin", "--env-file", "/nonexistent"]
    assert cli.main(argv) == 1
    assert "ít nhất" in capsys.readouterr().err


def test_password_stdin_empty_input_is_rejected(monkeypatch, capsys):
    _forbid_db(monkeypatch)
    _stdin(monkeypatch, "")
    argv = ["create-user", "--username", "alice", "--password-stdin", "--env-file", "/nonexistent"]
    assert cli.main(argv) == 1
    assert "Lỗi" in capsys.readouterr().err


def test_password_flag_is_not_an_abbreviation_of_password_stdin(capsys):
    # allow_abbrev=False: `--password` không được lặng lẽ thành `--password-stdin`
    with pytest.raises(SystemExit):
        cli.main(["create-user", "--username", "alice", "--password"])
    assert "unrecognized arguments" in capsys.readouterr().err


# ---------------------------------------------------------------- has-users
def _has_users_returns(monkeypatch, value=None, exc=None):
    async def fake():
        if exc is not None:
            raise exc
        return value

    monkeypatch.setattr(cli, "_has_active_users", fake)


def test_has_users_yes(monkeypatch, capsys):
    _has_users_returns(monkeypatch, True)
    assert cli.main(["has-users", "--env-file", "/nonexistent"]) == 0
    assert capsys.readouterr().out.strip() == "1"


def test_has_users_no(monkeypatch, capsys):
    _has_users_returns(monkeypatch, False)
    assert cli.main(["has-users", "--env-file", "/nonexistent"]) == 1
    assert capsys.readouterr().out.strip() == "0"


def test_has_users_config_error(monkeypatch, capsys):
    from co2.storage.config import ConfigError

    _has_users_returns(monkeypatch, exc=ConfigError("thiếu POSTGRES_PASSWORD"))
    assert cli.main(["has-users", "--env-file", "/nonexistent"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "POSTGRES_PASSWORD" in captured.err


def test_has_users_db_error_does_not_leak_details(monkeypatch, capsys):
    _has_users_returns(monkeypatch, exc=OSError("postgresql://co2:bi-mat@host/co2 refused"))
    assert cli.main(["has-users", "--env-file", "/nonexistent"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "bi-mat" not in captured.err
    assert "OSError" in captured.err


def test_has_users_rejects_unknown_arguments():
    with pytest.raises(SystemExit):
        cli.main(["has-users", "--password", "x"])
