"""Tiện ích nhỏ dùng chung cho `desktop.core` (không phụ thuộc module nào khác trong gói)."""

from __future__ import annotations

import subprocess
import sys
from typing import Any

_UNITS = ("B", "KiB", "MiB", "GiB", "TiB")


def hidden_window_kwargs() -> dict[str, Any]:
    """Tham số `subprocess` để không bật cửa sổ console khi chạy từ ứng dụng GUI trên Windows."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def format_bytes(n: float) -> str:
    """Dung lượng dễ đọc: `1536` -> `1.5 KiB`."""
    value = float(max(n, 0))
    for unit in _UNITS:
        if value < 1024 or unit == _UNITS[-1]:
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    raise AssertionError("không tới được")  # pragma: no cover


def tail_text(text: str, max_lines: int = 3, max_chars: int = 400) -> str:
    """Vài dòng cuối không rỗng của `text` (để đưa vào thông báo lỗi), cắt bớt nếu quá dài."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    out = " | ".join(lines[-max_lines:])
    return out if len(out) <= max_chars else "…" + out[-max_chars:]
