"""Giới hạn đăng nhập sai (U2a.8): tối đa N lần sai trong cửa sổ T, theo khóa `(tên, IP)`.

Đếm **trong bộ nhớ** của tiến trình: mất khi khởi động lại và không chia sẻ giữa nhiều tiến trình
(chạy `--workers > 1` thì giới hạn thực tế là N×số tiến trình). Đủ cho một tiến trình API; đổi sang
Redis khi cần (Redis đang hoãn). Chỉ đếm lần sai; đăng nhập đúng xóa bộ đếm của khóa đó.

Lưu ý khi chạy sau nginx: `request.client.host` là địa chỉ của proxy nên mọi người dùng chung một
IP, giới hạn thực chất là theo tên đăng nhập.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from threading import Lock

# Trần số khóa lưu cùng lúc (chống kẻ tấn công đổi tên liên tục để làm đầy bộ nhớ)
_MAX_KEYS = 10_000


class LoginLimiter:
    def __init__(
        self,
        max_failures: int,
        window_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_failures = max_failures
        self.window_s = window_s
        self._clock = clock
        self._failures: dict[tuple[str, str], deque[float]] = {}
        self._lock = Lock()

    def _prune(self, key: tuple[str, str], now: float) -> deque[float]:
        dq = self._failures.get(key)
        if dq is None:
            return deque()
        while dq and now - dq[0] >= self.window_s:
            dq.popleft()
        if not dq:
            del self._failures[key]
            return deque()
        return dq

    def retry_after(self, key: tuple[str, str]) -> int:
        """0 nếu được phép thử; ngược lại số giây phải chờ (làm tròn lên)."""
        with self._lock:
            now = self._clock()
            dq = self._prune(key, now)
            if len(dq) < self.max_failures:
                return 0
            return max(1, int(dq[0] + self.window_s - now) + 1)

    def record_failure(self, key: tuple[str, str]) -> None:
        with self._lock:
            now = self._clock()
            if key not in self._failures and len(self._failures) >= _MAX_KEYS:
                for k in [k for k in list(self._failures) if not self._prune(k, now)]:
                    self._failures.pop(k, None)
                if len(self._failures) >= _MAX_KEYS:
                    # Vẫn đầy: bỏ khóa cũ nhất (thứ tự chèn của dict)
                    self._failures.pop(next(iter(self._failures)))
            self._failures.setdefault(key, deque()).append(now)

    def reset(self, key: tuple[str, str]) -> None:
        with self._lock:
            self._failures.pop(key, None)
