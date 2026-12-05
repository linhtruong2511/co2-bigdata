"""Điểm truy cập duy nhất tới Postgres + object storage (M3)."""

from co2.storage import paths
from co2.storage.catalog import Registered, register_raw_file, upsert_product
from co2.storage.config import ConfigError, Settings
from co2.storage.db import check_postgres, get_engine, make_engine
from co2.storage.s3 import BUCKETS, check_s3, get_filesystem, make_filesystem

__all__ = [
    "BUCKETS",
    "ConfigError",
    "Registered",
    "Settings",
    "check_postgres",
    "check_s3",
    "get_engine",
    "get_filesystem",
    "make_engine",
    "make_filesystem",
    "paths",
    "register_raw_file",
    "upsert_product",
]
