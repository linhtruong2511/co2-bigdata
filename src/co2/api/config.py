"""Cấu hình riêng của API, đọc từ biến môi trường (không tự nạp `.env`).

Kết nối Postgres/S3 dùng lại `co2.storage.config.Settings`; ở đây chỉ có phần của API.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from co2.storage.config import ConfigError

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


@dataclass(frozen=True)
class ApiSettings:
    # Origin được phép gọi API từ trình duyệt. Rỗng = không bật CORS (FE phục vụ cùng origin
    # qua nginx/proxy của Vite, nên mặc định không cần).
    cors_origins: tuple[str, ...] = ()
    # Trần của tham số `limit` ở các endpoint trả danh sách/điểm (legacy: mặc định 25 000, trần 100 000).
    max_limit: int = 100_000
    # Bật yêu cầu đăng nhập. Mặc định BẬT; chỉ tắt khi dev local (làm ở U2a.7, hiện chưa có tác dụng).
    auth_enabled: bool = True
    # Thời gian chờ tối đa cho mỗi phép kiểm tra phụ thuộc ở /health (giây).
    health_timeout_s: float = 3.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ApiSettings:
        env = os.environ if env is None else env
        default = cls()

        def get(name: str) -> str | None:
            value = env.get(name)
            return value.strip() if value and value.strip() else None

        origins = default.cors_origins
        if raw := get("API_CORS_ORIGINS"):
            origins = tuple(o.strip().rstrip("/") for o in raw.split(",") if o.strip())
            if "*" in origins:
                raise ConfigError("API_CORS_ORIGINS không được chứa '*': liệt kê origin cụ thể")

        max_limit = default.max_limit
        if raw := get("API_MAX_LIMIT"):
            try:
                max_limit = int(raw)
            except ValueError:
                raise ConfigError(f"API_MAX_LIMIT phải là số nguyên, nhận được {raw!r}") from None
            if max_limit < 1:
                raise ConfigError(f"API_MAX_LIMIT phải >= 1, nhận được {max_limit}")

        auth_enabled = default.auth_enabled
        if raw := get("API_AUTH_ENABLED"):
            low = raw.lower()
            if low in _TRUE:
                auth_enabled = True
            elif low in _FALSE:
                auth_enabled = False
            else:
                raise ConfigError(f"API_AUTH_ENABLED phải là true/false, nhận được {raw!r}")

        health_timeout = default.health_timeout_s
        if raw := get("API_HEALTH_TIMEOUT_S"):
            try:
                health_timeout = float(raw)
            except ValueError:
                raise ConfigError(f"API_HEALTH_TIMEOUT_S phải là số, nhận được {raw!r}") from None
            if health_timeout <= 0:
                raise ConfigError(f"API_HEALTH_TIMEOUT_S phải > 0, nhận được {health_timeout}")

        return cls(
            cors_origins=origins,
            max_limit=max_limit,
            auth_enabled=auth_enabled,
            health_timeout_s=health_timeout,
        )
