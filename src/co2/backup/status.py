"""Trạng thái lần chạy gần nhất của từng loại backup, ghi vào `status/<loại>.json` để giao diện đọc.

Tiến trình backup tự ghi (CLI hay tiến trình con do API khởi chạy đều như nhau). Tệp được thay nguyên tử
(ghi tạm rồi `os.replace`), nên người đọc không bao giờ thấy nửa chừng.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import UTC, datetime
from typing import Any

from co2.backup import lock
from co2.backup.layout import Layout


def _now() -> str:
    return datetime.now(UTC).isoformat()


class StatusWriter:
    """Ghi tiến độ của một lần chạy. An toàn khi gọi từ nhiều luồng; `update` bị giãn tối đa
    `min_interval` giây một lần ghi (trừ khi `force`) để vòng lặp hàng nghìn object không ghi đĩa liên tục."""

    def __init__(
        self,
        layout: Layout,
        kind: str,
        run_id: str,
        *,
        op: str = "create",
        trigger: str = "cli",
        min_interval: float = 0.5,
    ):
        self._path = layout.status_file(kind)
        self._lock = threading.Lock()
        self._min_interval = min_interval
        self._last_write = 0.0
        self.kind = kind
        self.run_id = run_id
        self.data: dict[str, Any] = {
            "kind": kind,
            "id": run_id,
            "op": op,  # create | verify | restore
            "state": "running",  # running | ok | partial | error
            "trigger": trigger,  # cli | api
            "phase": "",
            "message": "",
            "progress": None,  # 0..100, None = chưa biết
            "pid": os.getpid(),
            "started_at": _now(),
            "updated_at": _now(),
            "finished_at": None,
            "error": None,
            "summary": None,
        }

    def start(self) -> None:
        with self._lock:
            self._write()

    def update(
        self,
        phase: str | None = None,
        message: str | None = None,
        progress: float | None = None,
        *,
        force: bool = False,
    ) -> None:
        with self._lock:
            if phase is not None:
                self.data["phase"] = phase
            if message is not None:
                self.data["message"] = message
            if progress is not None:
                self.data["progress"] = round(max(0.0, min(100.0, progress)), 1)
            self.data["updated_at"] = _now()
            if force or time.monotonic() - self._last_write >= self._min_interval:
                self._write()

    def finish(
        self,
        state: str,
        message: str = "",
        *,
        error: str | None = None,
        summary: dict | None = None,
    ) -> None:
        with self._lock:
            self.data.update(
                state=state,
                message=message,
                error=error,
                summary=summary,
                finished_at=_now(),
                updated_at=_now(),
            )
            if state in ("ok", "partial"):
                self.data["progress"] = 100.0
            self._write()

    def _write(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(f"{self._path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, default=str), encoding="utf-8")
        os.replace(tmp, self._path)
        self._last_write = time.monotonic()


def read_status(layout: Layout, kind: str) -> dict[str, Any] | None:
    path = layout.status_file(kind)
    for _ in range(5):  # Windows có thể từ chối đọc đúng lúc `os.replace`
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            time.sleep(0.05)
            continue
        return data if isinstance(data, dict) else None
    return None


def current_job(layout: Layout, kind: str) -> dict[str, Any] | None:
    """Trạng thái lần chạy gần nhất. Nếu tệp ghi `running` mà không còn ai giữ khóa (tiến trình bị giết,
    container khởi động lại) thì trả `state="interrupted"` để giao diện không treo ở "đang chạy"."""
    data = read_status(layout, kind)
    if data and data.get("state") == "running" and lock.holder(layout.lock_file(kind)) is None:
        data = {
            **data,
            "state": "interrupted",
            "message": "Tiến trình backup đã dừng đột ngột (khởi động lại hoặc bị kết thúc)",
        }
    return data
