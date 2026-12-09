"""Khóa chống chạy chồng theo loại backup, bằng tệp tạo nguyên tử (`O_EXCL`) trong `.locks/`.

Tệp khóa ghi `pid`, `host`, `started_at`; một luồng nền cập nhật mtime mỗi `HEARTBEAT_S` giây khi đang giữ
khóa. Khóa bị coi là **treo** (giành lại được) khi:

- cùng máy (hostname) và `pid` đã chết, hoặc
- không cập nhật mtime quá `STALE_AFTER_S` giây (tiến trình chết trên máy khác, ví dụ thư mục dùng chung).

Giới hạn đã biết: hai tiến trình cùng thấy một khóa treo và cùng giành lại có thể giẫm lên nhau trong
một khoảng rất hẹp; chấp nhận được ở quy mô một quản trị viên.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from co2.backup.errors import BackupBusy

STALE_AFTER_S = 300.0
HEARTBEAT_S = 30.0
_WIN_STILL_ACTIVE = 259  # mã thoát của tiến trình Windows còn chạy


def pid_alive(pid: int | None) -> bool:
    """Tiến trình `pid` còn chạy không (có nhánh riêng cho Windows: `os.kill(pid, 0)` ở đó sẽ KẾT THÚC nó)."""
    if not pid or pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == _WIN_STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # tiến trình zombie (đã kết thúc, chưa được thu hồi) coi như đã chết
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def _read_info(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _is_stale(path: Path, info: dict | None, stale_after: float) -> bool:
    try:
        age = time.time() - path.stat().st_mtime
    except FileNotFoundError:
        return False  # vừa được giải phóng
    if age > stale_after:
        return True
    return bool(
        info and info.get("host") == socket.gethostname() and not pid_alive(info.get("pid"))
    )


def holder(path: Path, *, stale_after: float = STALE_AFTER_S) -> dict | None:
    """Thông tin tiến trình đang giữ khóa; `None` nếu không ai giữ (hoặc khóa đã treo).

    Tệp vừa tạo mà nội dung chưa kịp ghi trả `{}` (vẫn là đang giữ)."""
    if not path.exists():
        return None
    info = _read_info(path)
    if _is_stale(path, info, stale_after):
        return None
    return info or {}


@contextmanager
def locked(
    path: Path,
    kind: str,
    *,
    stale_after: float = STALE_AFTER_S,
    heartbeat: float = HEARTBEAT_S,
) -> Iterator[None]:
    """Giữ khóa `path` trong khối `with`; ném `BackupBusy` nếu đang có tiến trình khác giữ."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {
            "pid": os.getpid(),
            "host": socket.gethostname(),
            "started_at": datetime.now(UTC).isoformat(),
        }
    )
    for _ in range(3):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            info = _read_info(path)
            if _is_stale(path, info, stale_after):
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()
                continue
            raise BackupBusy(kind, info) from None
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
        break
    else:
        raise BackupBusy(kind)

    stop = threading.Event()

    def _beat() -> None:
        while not stop.wait(heartbeat):
            with contextlib.suppress(OSError):
                os.utime(path)

    beat = threading.Thread(target=_beat, name=f"backup-lock-{kind}", daemon=True)
    beat.start()
    try:
        yield
    finally:
        stop.set()
        beat.join(timeout=2)
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
