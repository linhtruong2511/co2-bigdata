"""desktop.core.user_setup: has-users và create-user qua stdin (Runner giả)."""

from __future__ import annotations

import pytest

from desktop.core import user_setup as us
from desktop.core.compose import CommandResult

PASSWORD = "mat-khau-rat-bi-mat-1"


def _exec_calls(runner):
    return [c for c in runner.calls if c[0] == "exec"]


# ---------------------------------------------------------------- has_users
@pytest.mark.parametrize(("code", "expected"), [(0, True), (1, False)])
def test_has_users_maps_exit_codes(fake_runner, code, expected):
    fake_runner.queue("exec", CommandResult(code, stdout="1\n" if code == 0 else "0\n"))
    assert us.has_users(fake_runner) is expected
    ((_, service, command, _),) = _exec_calls(fake_runner)
    assert service == "api" and command == ["python", "-m", "co2.api", "has-users"]


def test_has_users_raises_on_configuration_or_database_error(fake_runner):
    fake_runner.queue("exec", CommandResult(2, stderr="Lỗi CSDL: OperationalError\n"))
    with pytest.raises(us.UserSetupError, match="OperationalError"):
        us.has_users(fake_runner)


def test_has_users_raises_on_unexpected_exit_codes(fake_runner):
    fake_runner.queue("exec", CommandResult(137, stderr="killed"))
    with pytest.raises(us.UserSetupError, match="137"):
        us.has_users(fake_runner)


def test_has_users_cancelled(fake_runner):
    fake_runner.queue("exec", CommandResult(-1, cancelled=True))
    with pytest.raises(us.UserSetupError, match="hủy"):
        us.has_users(fake_runner)


# ---------------------------------------------------------------- create_first_user
def test_create_user_sends_the_password_only_through_stdin(fake_runner):
    result = us.create_first_user(fake_runner, "  Admin ", PASSWORD)
    assert result.created and result.username == "admin"
    ((_, service, command, kwargs),) = _exec_calls(fake_runner)
    assert service == "api"
    assert command == [
        "python",
        "-m",
        "co2.api",
        "create-user",
        "--username",
        "admin",
        "--password-stdin",
    ]
    assert kwargs["stdin_text"] == PASSWORD + "\n"
    assert PASSWORD not in " ".join(command)
    assert PASSWORD not in repr(result) and PASSWORD not in result.message
    assert "env" not in kwargs or PASSWORD not in str(kwargs.get("env"))


def test_create_user_failure_never_echoes_the_password(fake_runner):
    fake_runner.queue(
        "exec", CommandResult(1, stderr=f"Lỗi: tên đăng nhập đã tồn tại ({PASSWORD})\n")
    )
    with pytest.raises(us.UserSetupError) as exc:
        us.create_first_user(fake_runner, "admin", PASSWORD)
    assert PASSWORD not in str(exc.value)
    assert "********" in str(exc.value) and "mã 1" in str(exc.value)


def test_create_user_cancelled(fake_runner):
    fake_runner.queue("exec", CommandResult(-1, cancelled=True))
    with pytest.raises(us.UserSetupError, match="hủy"):
        us.create_first_user(fake_runner, "admin", PASSWORD)


@pytest.mark.parametrize("username", ["ab", "a b", "_admin", "x" * 65, "", "tên-có-dấu-é"])
def test_invalid_usernames_never_reach_docker(fake_runner, username):
    with pytest.raises(us.UserSetupError, match="Tên đăng nhập"):
        us.create_first_user(fake_runner, username, PASSWORD)
    assert fake_runner.calls == []


@pytest.mark.parametrize(
    ("password", "message"),
    [
        ("ngan", "ít nhất 10"),
        ("x" * 129, "quá 128"),
        ("mat-khau-hop-le\nthem-dong", "xuống dòng"),
        ("mat-khau-hop-le\r", "xuống dòng"),
    ],
)
def test_invalid_passwords_never_reach_docker(fake_runner, password, message):
    with pytest.raises(us.UserSetupError, match=message):
        us.create_first_user(fake_runner, "admin", password)
    assert fake_runner.calls == []


def test_username_is_normalized_like_the_server():
    assert us.normalize_username("  Alice.Smith@Lab ") == "alice.smith@lab"


def test_password_boundaries():
    us.validate_password("x" * us.MIN_PASSWORD_LEN)
    us.validate_password("x" * us.MAX_PASSWORD_LEN)


# ---------------------------------------------------------------- ensure_first_user
def test_ensure_skips_when_a_user_already_exists(fake_runner):
    fake_runner.queue("exec", CommandResult(0))
    result = us.ensure_first_user(fake_runner, "admin", PASSWORD)
    assert not result.created and "bỏ qua" in result.message
    assert len(_exec_calls(fake_runner)) == 1  # chỉ has-users, không create-user


def test_ensure_creates_when_there_are_no_users(fake_runner):
    fake_runner.queue("exec", CommandResult(1), CommandResult(0))
    result = us.ensure_first_user(fake_runner, "Admin", PASSWORD)
    assert result.created and result.username == "admin"
    commands = [c[2] for c in _exec_calls(fake_runner)]
    assert commands[0][-1] == "has-users" and "create-user" in commands[1]


def test_ensure_validates_before_asking_docker(fake_runner):
    with pytest.raises(us.UserSetupError):
        us.ensure_first_user(fake_runner, "admin", "ngan")
    assert fake_runner.calls == []


def test_ensure_propagates_has_users_errors_without_creating(fake_runner):
    fake_runner.queue("exec", CommandResult(2, stderr="Lỗi CSDL"))
    with pytest.raises(us.UserSetupError):
        us.ensure_first_user(fake_runner, "admin", PASSWORD)
    assert len(_exec_calls(fake_runner)) == 1


def test_user_setup_works_with_the_real_runner_and_a_fake_popen(make_runner):
    """Tích hợp mỏng: lệnh docker thật sự được dựng đúng và mật khẩu đi qua stdin của tiến trình."""
    runner, popen = make_runner([{"rc": 1}, {"out": "Đã tạo người dùng 'admin'.\n", "rc": 0}])
    result = us.ensure_first_user(runner, "admin", PASSWORD)
    assert result.created
    has_cmd, create_cmd = (p.cmd for p in popen.made)
    assert has_cmd[4:] == ["exec", "-T", "api", "python", "-m", "co2.api", "has-users"]
    assert create_cmd[-1] == "--password-stdin" and PASSWORD not in " ".join(create_cmd)
    assert popen.made[1].stdin.data == PASSWORD + "\n" and popen.made[1].stdin.closed
