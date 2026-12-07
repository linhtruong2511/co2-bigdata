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
