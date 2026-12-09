"""Fixture cho test `co2.analysis`: thư mục làm việc tạm, và chặn mọi truy cập S3/Postgres thật.

Không dùng Docker: các hàm đọc kho dữ liệu của nền tảng (`_station_parquet_files`, `_db_station_meta`,
`_lake_files`) bị thay bằng bản giả; test cần dữ liệu "kho" tự thay lại bằng `monkeypatch`.
"""

from __future__ import annotations

import pytest

from co2.analysis import datasources as ds

# Bản gốc, lấy lúc nạp conftest (trước khi fixture autouse thay bằng bản giả), cho test cần chạy thật.
REAL_LAKE_FILES = ds._lake_files


@pytest.fixture(autouse=True)
def analysis_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    monkeypatch.setattr(ds, "_station_parquet_files", list)

    def _no_db():
        raise RuntimeError("không có Postgres trong test")

    monkeypatch.setattr(ds, "_db_station_meta", _no_db)
    monkeypatch.setattr(ds, "_lake_files", lambda label, start, end: [])
    return tmp_path / "analysis"


@pytest.fixture
def real_lake_files():
    return REAL_LAKE_FILES
