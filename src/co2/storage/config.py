"""Cấu hình kết nối Postgres + S3, đọc từ biến môi trường.

Dùng chung tên biến với `deploy/.env` (cấp cho docker compose), nên không cần
khai báo hai lần. Mật khẩu/khóa bắt buộc phải có, không có giá trị mặc định.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field


class ConfigError(RuntimeError):
    """Thiếu hoặc sai biến môi trường bắt buộc."""


@dataclass(frozen=True)
class PostgresSettings:
    host: str
    port: int
    user: str
    password: str = field(repr=False)
    database: str


@dataclass(frozen=True)
class S3Settings:
    endpoint_url: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    region: str


@dataclass(frozen=True)
class Settings:
    postgres: PostgresSettings
    s3: S3Settings

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        def required(name: str) -> str:
            value = env.get(name)
            if not value:
                raise ConfigError(f"Thiếu biến môi trường bắt buộc: {name}")
            return value

        def port(name: str, default: int) -> int:
            raw = env.get(name)
            if not raw:
                return default
            try:
                return int(raw)
            except ValueError:
                raise ConfigError(f"{name} phải là số nguyên, nhận được {raw!r}") from None

        # Dùng 127.0.0.1 thay vì "localhost": trên Windows/Docker, localhost có thể
        # phân giải sang IPv6 trong khi cổng chỉ bind IPv4 (đã gặp ở healthcheck).
        pg = PostgresSettings(
            host=env.get("POSTGRES_HOST") or "127.0.0.1",
            port=port("POSTGRES_PORT", 5432),
            user=required("POSTGRES_USER"),
            password=required("POSTGRES_PASSWORD"),
            database=env.get("POSTGRES_DB") or "co2",
        )
        s3 = S3Settings(
            endpoint_url=env.get("S3_ENDPOINT_URL") or f"http://127.0.0.1:{port('S3_PORT', 8333)}",
            access_key=required("S3_ACCESS_KEY"),
            secret_key=required("S3_SECRET_KEY"),
            region=env.get("S3_REGION") or "us-east-1",
        )
        return cls(postgres=pg, s3=s3)
