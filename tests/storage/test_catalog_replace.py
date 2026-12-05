"""Test `get_raw_file` và `replace_rejected_raw_file` (cần Postgres thật qua docker compose)."""

from __future__ import annotations

import pytest

from co2.storage.catalog import get_raw_file, register_raw_file, replace_rejected_raw_file

pytestmark = pytest.mark.integration

KEY = {"source": "oco2", "product": "p", "version": "11.3r", "file_name": "f.nc4"}


def _register(engine, **kw):
    return register_raw_file(**KEY, object_key="raw/oco2/v11.3r/f.nc4", engine=engine, **kw)


def test_get_raw_file_found_and_missing(migrated):
    assert get_raw_file(**KEY, engine=migrated) is None
    reg = _register(migrated, checksum="a" * 64)
    rec = get_raw_file(**{**KEY, "version": "v11.3r"}, engine=migrated)  # version được chuẩn hóa
    assert rec.id == reg.id and rec.checksum == "a" * 64 and rec.status == "REGISTERED"
    assert get_raw_file(**{**KEY, "file_name": "khac.nc4"}, engine=migrated) is None


def test_replace_rejected_turns_it_into_registered(migrated):
    reg = _register(migrated, status="REJECTED", reject_reason="hong", checksum="a" * 64)
    ok = replace_rejected_raw_file(
        **KEY,
        object_key="raw/oco2/v11.3r/new.nc4",
        size_bytes=5,
        checksum="b" * 64,
        engine=migrated,
    )
    assert ok
    rec = get_raw_file(**KEY, engine=migrated)
    assert rec.id == reg.id  # cùng dòng
    assert (rec.status, rec.reject_reason, rec.checksum) == ("REGISTERED", None, "b" * 64)
    assert rec.object_key.endswith("new.nc4") and rec.size_bytes == 5


def test_replace_never_touches_registered_rows(migrated):
    """RAW bất biến: dòng REGISTERED không bao giờ bị ghi đè."""
    _register(migrated, checksum="a" * 64)
    assert not replace_rejected_raw_file(
        **KEY, object_key="x/y", checksum="b" * 64, engine=migrated
    )
    rec = get_raw_file(**KEY, engine=migrated)
    assert rec.checksum == "a" * 64 and rec.object_key == "raw/oco2/v11.3r/f.nc4"


def test_replace_missing_row_returns_false(migrated):
    assert not replace_rejected_raw_file(**KEY, object_key="x/y", engine=migrated)
    assert get_raw_file(**KEY, engine=migrated) is None
