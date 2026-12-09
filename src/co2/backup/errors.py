"""Lỗi của package sao lưu."""

from __future__ import annotations


class BackupError(RuntimeError):
    """Lỗi có thể nêu thẳng cho người dùng (thông báo không chứa mật khẩu hay khóa truy cập)."""


class BackupBusy(BackupError):
    """Một lần chạy cùng loại đang giữ khóa."""

    def __init__(self, kind: str, info: dict | None = None):
        self.kind = kind
        self.info = info or {}
        super().__init__(f"Đang có một lần backup '{kind}' chạy (pid {self.info.get('pid', '?')})")
