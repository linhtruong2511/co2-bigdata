"""Cấu hình sao lưu, đọc từ biến môi trường (không tự nạp `.env`; CLI tự nạp, xem `__main__`).

| Biến | Ý nghĩa | Mặc định |
| --- | --- | --- |
| `BACKUP_DIR` | thư mục gốc chứa backup (**bắt buộc**) | - |
| `BACKUP_KEEP` | số snapshot DB giữ lại | 7 |
| `BACKUP_BUCKETS` | bucket S3 sao lưu, cách nhau bằng dấu phẩy | `raw,processed,products,models` |
| `BACKUP_DATABASES` | CSDL Postgres sao lưu | `co2,airflow,mlflow` |
| `BACKUP_WORKERS` | số luồng chép object S3 | 8 |

`tmp` không nằm trong danh sách bucket mặc định: lifecycle tự xóa sau 7 ngày.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from co2.storage.config import ConfigError

DEFAULT_BUCKETS = ("raw", "processed", "products", "models")
DEFAULT_DATABASES = ("co2", "airflow", "mlflow")

# Tên bucket S3 / CSDL được dùng làm tên thư mục và tên lệnh: chỉ nhận ký tự an toàn.
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}$")
_DB_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,62}$")


def check_bucket_name(name: str) -> str:
    if not _BUCKET_RE.fullmatch(name):
        raise ConfigError(f"Tên bucket không hợp lệ: {name!r}")
    return name


def check_database_name(name: str) -> str:
    if not _DB_RE.fullmatch(name):
        raise ConfigError(f"Tên CSDL không hợp lệ: {name!r}")
    return name


@dataclass(frozen=True)
class BackupSettings:
    root: Path
    keep: int = 7
    buckets: tuple[str, ...] = DEFAULT_BUCKETS
    databases: tuple[str, ...] = DEFAULT_DATABASES
    workers: int = 8

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> BackupSettings:
        env = os.environ if env is None else env

        def get(name: str) -> str | None:
            value = env.get(name)
            return value.strip() if value and value.strip() else None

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

        def names(name: str, default: tuple[str, ...], check) -> tuple[str, ...]:
            raw = get(name)
            if raw is None:
                return default
            items = tuple(dict.fromkeys(p.strip() for p in raw.split(",") if p.strip()))
            if not items:
                raise ConfigError(f"{name} không được rỗng")
            return tuple(check(i) for i in items)

        root = get("BACKUP_DIR")
        if root is None:
            raise ConfigError(
                "Thiếu biến môi trường BACKUP_DIR (thư mục chứa backup; trong Docker là /backups)"
            )
        return cls(
            root=Path(root),
            keep=positive_int("BACKUP_KEEP", cls.keep),
            buckets=names("BACKUP_BUCKETS", DEFAULT_BUCKETS, check_bucket_name),
            databases=names("BACKUP_DATABASES", DEFAULT_DATABASES, check_database_name),
            workers=positive_int("BACKUP_WORKERS", cls.workers),
        )
