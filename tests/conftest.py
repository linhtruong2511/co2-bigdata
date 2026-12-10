"""Fixture dùng chung cho mọi test.

- Nạp .env ở gốc repo (nếu có) để test tích hợp dùng đúng thông tin của stack Compose; biến đã có
  sẵn trong môi trường không bị ghi đè.
- CSDL Postgres tạm (không đụng CSDL `co2` thật): `temp_engine`, `migrated`, `alembic_config`.
- `make_lite_file`: tạo tệp OCO-2 Lite nhỏ (HDF5) giống cấu trúc thật, cho test M1/M4.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from sqlalchemy import Engine, text

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)

from co2.storage.config import Settings
from co2.storage.db import make_engine


def make_alembic_config(engine: Engine) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["engine"] = engine
    return cfg


@pytest.fixture
def alembic_config():
    """Hàm `engine -> Config` của Alembic trỏ vào CSDL đó."""
    return make_alembic_config


@contextmanager
def _temp_database(template: str | None = None):
    """Tạo CSDL tạm (trống, hoặc nhân bản từ `template`), trả engine, xóa khi xong."""
    pg = Settings.from_env().postgres
    admin = make_engine(pg, isolation_level="AUTOCOMMIT")
    name = f"co2_migtest_{uuid.uuid4().hex[:10]}"
    create = f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{template}"' if template else "")
    with admin.connect() as conn:
        conn.execute(text(create))
    engine = make_engine(replace(pg, database=name))
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def temp_engine():
    """CSDL tạm TRỐNG (cho test migration chạy upgrade từ đầu)."""
    with _temp_database() as engine:
        yield engine


@pytest.fixture(scope="session")
def _migrated_template():
    """CSDL mẫu đã `alembic upgrade head`, dựng MỘT lần mỗi phiên. Không ai kết nối vào nó sau khi
    dựng xong (Postgres không cho nhân bản CSDL đang có kết nối)."""
    with _temp_database() as engine:
        command.upgrade(make_alembic_config(engine), "head")
        engine.dispose()
        yield engine.url.database


@pytest.fixture
def migrated(_migrated_template):
    """CSDL tạm đã ở `head`, nhân bản từ CSDL mẫu (nhanh hơn chạy lại migration ở mỗi test)."""
    with _temp_database(template=_migrated_template) as engine:
        yield engine


@pytest.fixture
def make_lite_file():
    """Hàm tạo tệp OCO-2 Lite giả lập: ``make(path, lat=..., lon=..., ...) -> Path``.

    Mặc định: 6 sounding, 4 trong AOI Việt Nam, thời gian trong ngày ``day`` (UTC). Tham số
    ``drop`` bỏ một biến (tạo tệp thiếu biến), ``time_units`` đổi đơn vị thời gian.
    """
    import h5py
    import numpy as np

    def make(
        path: Path,
        *,
        day: date = date(2026, 1, 1),
        lat=(10.0, 12.0, 20.0, 24.0, -30.0, 50.0),
        lon=(105.0, 108.0, 102.0, 110.0, 120.0, 0.0),
        drop: str | None = None,
        time_units: str = "seconds since 1970-01-01 00:00:00",
        t_offset_s: float = 0.0,
    ) -> Path:
        n = len(lat)
        t0 = datetime(day.year, day.month, day.day, 1, tzinfo=UTC).timestamp() + t_offset_s
        data = {
            "xco2": np.linspace(410.0, 415.0, n, dtype="f4"),
            "xco2_uncertainty": np.full(n, 0.5, dtype="f4"),
            "xco2_quality_flag": np.zeros(n, dtype="i1"),
            "latitude": np.asarray(lat, dtype="f4"),
            "longitude": np.asarray(lon, dtype="f4"),
            "time": t0 + np.arange(n) * 60.0,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        with h5py.File(path, "w") as f:
            for name, values in data.items():
                if name == drop:
                    continue
                ds = f.create_dataset(name, data=values)
                if name == "time":
                    ds.attrs["units"] = time_units
        return path

    return make


@pytest.fixture
def raw_version():
    """Phiên bản ngẫu nhiên cho tệp RAW của test: object nằm dưới ``raw/oco2/<version>/`` riêng
    và bị xóa sau test (không đụng dữ liệu thật trong bucket raw)."""
    from co2.storage import get_filesystem

    v = f"vtest{uuid.uuid4().hex[:8]}"
    yield v
    fs = get_filesystem()
    fs.invalidate_cache()
    if fs.exists(f"raw/oco2/{v}"):
        fs.rm(f"raw/oco2/{v}", recursive=True)


@pytest.fixture
def layout():
    """``Layout`` ghi vào tiền tố ``processed/_test_<id>/`` (xóa sau test)."""
    from co2.processing.writer import Layout
    from co2.storage import get_filesystem

    prefix = f"processed/_test_{uuid.uuid4().hex[:10]}"
    yield Layout(prefix=prefix)
    fs = get_filesystem()
    fs.invalidate_cache()
    if fs.exists(prefix):
        fs.rm(prefix, recursive=True)
