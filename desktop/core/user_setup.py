"""Tạo người dùng đầu tiên qua container `api`: `has-users` rồi `create-user --password-stdin`.

Mật khẩu chỉ đi qua stdin của `docker compose exec -T` (không nằm trong argv, không ghi log, và bị che nếu
vô tình xuất hiện trong thông báo lỗi). Luật tên/mật khẩu phản chiếu `co2.api.users`/`co2.api.security`
(không import `co2`) để báo lỗi sớm; máy chủ vẫn là nơi kiểm tra cuối cùng.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from desktop.core.compose import ComposeRunner

API_SERVICE = "api"
USERNAME_RE = re.compile(r"[a-z0-9][a-z0-9._@-]{2,63}")
MIN_PASSWORD_LEN = 10
MAX_PASSWORD_LEN = 128


class UserSetupError(Exception):
    """Lỗi kiểm tra đầu vào hoặc lệnh trong container thất bại (thông báo không chứa mật khẩu)."""


@dataclass(frozen=True)
class UserSetupResult:
    created: bool
    username: str | None = None
    message: str = ""


def normalize_username(raw: str) -> str:
    name = raw.strip().lower()
    if not USERNAME_RE.fullmatch(name):
        raise UserSetupError(
            "Tên đăng nhập dài 3–64 ký tự, gồm chữ, số và . _ @ - (bắt đầu bằng chữ hoặc số)"
        )
    return name


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LEN:
        raise UserSetupError(f"Mật khẩu phải dài ít nhất {MIN_PASSWORD_LEN} ký tự")
    if len(password) > MAX_PASSWORD_LEN:
        raise UserSetupError(f"Mật khẩu không được dài quá {MAX_PASSWORD_LEN} ký tự")
    if "\n" in password or "\r" in password:
        raise UserSetupError("Mật khẩu không được chứa ký tự xuống dòng")


def _mask(text: str, secret: str) -> str:
    return text.replace(secret, "********") if secret else text


def has_users(runner: ComposeRunner) -> bool:
    """Đã có người dùng hoạt động chưa (mã thoát 0 = có, 1 = chưa, khác = lỗi cấu hình/CSDL)."""
    res = runner.exec_cmd(API_SERVICE, ["python", "-m", "co2.api", "has-users"])
    if res.cancelled:
        raise UserSetupError("Đã hủy")
    if res.returncode == 0:
        return True
    if res.returncode == 1:
        return False
    raise UserSetupError(
        f"Không kiểm tra được người dùng (mã {res.returncode}): {res.error_tail()}. "
        "Hãy chắc rằng migration đã chạy và API đã sẵn sàng."
    )


def create_first_user(runner: ComposeRunner, username: str, password: str) -> UserSetupResult:
    """Tạo người dùng bằng `create-user --password-stdin`; không kiểm `has-users` (xem `ensure_first_user`)."""
    name = normalize_username(username)
    validate_password(password)
    res = runner.exec_cmd(
        API_SERVICE,
        ["python", "-m", "co2.api", "create-user", "--username", name, "--password-stdin"],
        stdin_text=password + "\n",
    )
    if res.cancelled:
        raise UserSetupError("Đã hủy")
    if not res.ok:
        raise UserSetupError(
            f"Tạo người dùng thất bại (mã {res.returncode}): {_mask(res.error_tail(), password)}"
        )
    return UserSetupResult(True, name, f"Đã tạo người dùng {name!r}")


def ensure_first_user(runner: ComposeRunner, username: str, password: str) -> UserSetupResult:
    """Chỉ tạo khi chưa có người dùng hoạt động nào; đã có thì bỏ qua (chạy lại an toàn)."""
    normalize_username(username)
    validate_password(password)
    if has_users(runner):
        return UserSetupResult(False, None, "Đã có người dùng, bỏ qua bước tạo tài khoản đầu tiên")
    return create_first_user(runner, username, password)
