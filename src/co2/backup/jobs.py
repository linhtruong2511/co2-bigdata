"""Chạy một lần backup có khóa + trạng thái, và khởi chạy nó trong tiến trình con (cho API).

`run_job` là chỗ duy nhất bọc mọi thao tác ghi (tạo, kiểm tra, khôi phục): giữ khóa của loại đó, ghi
`status/<loại>.json`, rồi gọi hàm công việc `fn(layout, status)` (trả về dict có khóa `state`).

`spawn` + `wait_started` dành cho `co2.api.backups`: nút bấm chỉ chạy lại đúng CLI trong một tiến trình con
(không chạy luồng trong tiến trình API), nên CLI và giao diện dùng chung một đường mã.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

from co2.backup import lock
from co2.backup.config import BackupSettings
from co2.backup.errors import BackupError
from co2.backup.layout import Layout, new_id
from co2.backup.status import StatusWriter

# Mã thoát của CLI
EXIT_OK = 0
EXIT_FAILED = 1  # chạy xong nhưng có lỗi / kiểm tra không đạt
EXIT_USAGE = 2  # sai tham số hoặc cấu hình
EXIT_BUSY = 3  # đang có lần chạy cùng loại

JobFn = Callable[[Layout, StatusWriter], dict[str, Any]]


def run_job(
    settings: BackupSettings,
    kind: str,
    fn: JobFn,
    *,
    op: str = "create",
    trigger: str = "cli",
    run_id: str | None = None,
) -> dict[str, Any]:
    layout = Layout(settings.root)
    layout.ensure()
    with lock.locked(layout.lock_file(kind), kind):
        status = StatusWriter(layout, kind, run_id or new_id(), op=op, trigger=trigger)
        status.start()
        try:
            result = fn(layout, status)
        except BackupError as exc:
            status.finish("error", str(exc), error=str(exc))
            raise
        except Exception as exc:
            status.finish("error", "Lỗi không mong đợi", error=f"{type(exc).__name__}: {exc}")
            raise
        state = result.get("state", "ok")
        status.finish(state, result.get("message", ""), summary=result.get("summary"))
        return result


# ---------------------------------------------------------------- khởi chạy từ API
_PROCS: dict[int, subprocess.Popen] = {}


def reap() -> None:
    """Thu hồi các tiến trình con đã kết thúc (tránh zombie)."""
    for pid, proc in list(_PROCS.items()):
        if proc.poll() is not None:
            _PROCS.pop(pid, None)


def spawn(settings: BackupSettings, kind: str, args: list[str], *, run_id: str) -> subprocess.Popen:
    """Chạy `python -m co2.backup <kind> create --trigger api --run-id <id> <args>` ở nền, nhật ký vào
    `logs/`. Tiến trình con tự lấy khóa; nếu đang bận nó thoát với `EXIT_BUSY` (xem `wait_started`)."""
    layout = Layout(settings.root)
    layout.ensure()
    reap()
    cmd = [
        sys.executable,
        "-m",
        "co2.backup",
        kind,
        "create",
        "--trigger",
        "api",
        "--run-id",
        run_id,
        *args,
    ]
    env = dict(os.environ, BACKUP_DIR=str(settings.root), PYTHONUNBUFFERED="1")
    env["PYTHONIOENCODING"] = "utf-8"
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = (
            True  # không chết theo tín hiệu gửi cho nhóm tiến trình của API
        )
    with open(layout.log_file(kind, run_id), "ab") as log:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            **kwargs,
        )
    _PROCS[proc.pid] = proc
    return proc


def wait_started(proc: subprocess.Popen, layout: Layout, kind: str, *, timeout: float = 8.0) -> str:
    """Chờ tiến trình con lấy được khóa. Trả `"started"`, `"busy"` (nó thoát vì đã có lần chạy khác) hoặc
    `"failed"` (nó thoát lỗi ngay, ví dụ thiếu cấu hình; chi tiết ở `logs/`).

    Hết `timeout` mà chưa thấy khóa vẫn coi là `"started"` (import thư viện có thể chậm)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rc = proc.poll()
        if rc is not None:
            reap()
            if rc == EXIT_BUSY:
                return "busy"
            return "started" if rc == EXIT_OK else "failed"
        info = lock.holder(layout.lock_file(kind))
        if info and info.get("pid") == proc.pid:
            return "started"
        time.sleep(0.05)
    return "started"
