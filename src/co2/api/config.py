"""Cấu hình riêng của API, đọc từ biến môi trường (không tự nạp `.env`).

Kết nối Postgres/S3 dùng lại `co2.storage.config.Settings`; ở đây chỉ có phần của API.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from co2.storage.config import ConfigError

MIN_JWT_SECRET_LEN = 32
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


@dataclass(frozen=True)
class ApiSettings:
    # Origin được phép gọi API từ trình duyệt. Rỗng = không bật CORS (FE phục vụ cùng origin
    # qua nginx/proxy của Vite, nên mặc định không cần).
    cors_origins: tuple[str, ...] = ()
    # Trần của tham số `limit` ở các endpoint trả danh sách/điểm (legacy: mặc định 25 000, trần 100 000).
    max_limit: int = 100_000
    # Trần số dòng của một lần xuất tệp (`GET /admin/export`, U2.6); vượt thì cắt và báo trong header.
    export_max_rows: int = 1_000_000
    # Bật yêu cầu đăng nhập. Mặc định BẬT; chỉ tắt khi dev local (mọi request coi như người dùng
    # "dev", /auth/login vẫn chạy nếu có Postgres). KHÔNG tắt khi API có thể truy cập từ ngoài máy.
    auth_enabled: bool = True
    # Khóa ký JWT (HS256). Bắt buộc khi `auth_enabled`, KHÔNG có mặc định; `create_app` báo lỗi
    # nếu thiếu hoặc ngắn hơn `MIN_JWT_SECRET_LEN`. Sinh: python -c "import secrets;print(secrets.token_hex(32))"
    jwt_secret: str = field(default="", repr=False)
    # Thời hạn access token (phút). Không có refresh token: hết hạn thì đăng nhập lại.
    token_ttl_minutes: int = 60
    # Giới hạn đăng nhập sai theo (tên, IP): tối đa `login_max_failures` lần trong `login_window_minutes`.
    login_max_failures: int = 5
    login_window_minutes: int = 15
    # Thời gian chờ tối đa cho mỗi phép kiểm tra phụ thuộc ở /health (giây).
    health_timeout_s: float = 3.0
    # Airflow REST (U2.8): địa chỉ gốc của api-server (không kèm /api/v2) và tài khoản dịch vụ.
    # Rỗng = chưa cấu hình: các endpoint pipeline trả 503, phần còn lại của API không bị ảnh hưởng.
    airflow_url: str = ""
    airflow_username: str = "admin"
    airflow_password: str = field(default="", repr=False)
    # Chờ tối đa cho mỗi lệnh gọi Airflow (giây); hết giờ thì coi là không phản hồi (503).
    airflow_timeout_s: float = 10.0
    # Dashboard của Dask scheduler (U2.13), vd `http://dask-scheduler:8787`; chỉ để hỏi trạng thái worker.
    # Rỗng = chưa cấu hình: trang dịch vụ báo "unconfigured", phần còn lại của API không bị ảnh hưởng.
    dask_dashboard_url: str = ""
    # Thư mục backup (`/admin/backups`): `API_BACKUP_DIR`, không có thì dùng `BACKUP_DIR` (cùng biến với CLI
    # `python -m co2.backup`). Rỗng = chưa cấu hình: các endpoint backup trả 503, phần còn lại không ảnh hưởng.
    backup_dir: str = ""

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

        def positive_int(name: str, fallback: int) -> int:
            raw = get(name)
            if raw is None:
                return fallback
            try:
                value = int(raw)
            except ValueError:
                raise ConfigError(f"{name} phải là số nguyên, nhận được {raw!r}") from None
            if value < 1:
                raise ConfigError(f"{name} phải >= 1, nhận được {value}")
            return value

        health_timeout = default.health_timeout_s
        if raw := get("API_HEALTH_TIMEOUT_S"):
            try:
                health_timeout = float(raw)
            except ValueError:
                raise ConfigError(f"API_HEALTH_TIMEOUT_S phải là số, nhận được {raw!r}") from None
            if health_timeout <= 0:
                raise ConfigError(f"API_HEALTH_TIMEOUT_S phải > 0, nhận được {health_timeout}")

        airflow_timeout = default.airflow_timeout_s
        if raw := get("API_AIRFLOW_TIMEOUT_S"):
            try:
                airflow_timeout = float(raw)
            except ValueError:
                raise ConfigError(f"API_AIRFLOW_TIMEOUT_S phải là số, nhận được {raw!r}") from None
            if airflow_timeout <= 0:
                raise ConfigError(f"API_AIRFLOW_TIMEOUT_S phải > 0, nhận được {airflow_timeout}")

        airflow_url = (get("API_AIRFLOW_URL") or "").rstrip("/")
        if airflow_url and not airflow_url.startswith(("http://", "https://")):
            raise ConfigError(
                f"API_AIRFLOW_URL phải bắt đầu bằng http:// hoặc https://, nhận được {airflow_url!r}"
            )

        dask_url = (get("API_DASK_DASHBOARD_URL") or "").rstrip("/")
        if dask_url and not dask_url.startswith(("http://", "https://")):
            raise ConfigError(
                f"API_DASK_DASHBOARD_URL phải bắt đầu bằng http:// hoặc https://, nhận được {dask_url!r}"
            )

        return cls(
            cors_origins=origins,
            max_limit=max_limit,
            export_max_rows=positive_int("API_EXPORT_MAX_ROWS", default.export_max_rows),
            auth_enabled=auth_enabled,
            health_timeout_s=health_timeout,
            airflow_url=airflow_url,
            airflow_username=get("API_AIRFLOW_USERNAME") or default.airflow_username,
            airflow_password=get("API_AIRFLOW_PASSWORD") or "",
            airflow_timeout_s=airflow_timeout,
            dask_dashboard_url=dask_url,
            backup_dir=get("API_BACKUP_DIR") or get("BACKUP_DIR") or "",
            jwt_secret=get("API_JWT_SECRET") or "",
            token_ttl_minutes=positive_int("API_TOKEN_TTL_MINUTES", default.token_ttl_minutes),
            login_max_failures=positive_int("API_LOGIN_MAX_FAILURES", default.login_max_failures),
            login_window_minutes=positive_int(
                "API_LOGIN_WINDOW_MINUTES", default.login_window_minutes
            ),
        )

    def validate(self) -> None:
        """Kiểm tra cấu hình bắt buộc; `create_app` gọi hàm này nên thiếu khóa thì API không khởi
        động (không làm ở `from_env` để đọc cấu hình riêng lẻ vẫn dùng được trong test)."""
        if self.auth_enabled and len(self.jwt_secret) < MIN_JWT_SECRET_LEN:
            raise ConfigError(
                f"API_JWT_SECRET là bắt buộc và phải dài ít nhất {MIN_JWT_SECRET_LEN} ký tự "
                '(sinh bằng: python -c "import secrets;print(secrets.token_hex(32))")'
            )
