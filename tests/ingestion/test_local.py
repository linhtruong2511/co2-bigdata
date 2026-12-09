"""Test quét và nhập thư mục cục bộ (không cần Postgres/S3 nhờ mock danh mục/ingest_local_file)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from co2.ingestion import local as local_mod
from co2.ingestion.registrar import IngestResult


def test_scan_local_files_detects_dedups_and_ignores_misc(tmp_path):
    d1 = tmp_path / "part1"
    d2 = tmp_path / "part2"
    d1.mkdir()
    d2.mkdir()
    f_oco = d1 / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4"
    f_oco.write_bytes(b"abc123")
    f_oco_dup = d2 / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4"
    f_oco_dup.write_bytes(b"abc123")
    f_gos = tmp_path / "GOSAT2TFTS220210120_02SWFPV0220000018.h5"
    f_gos.write_bytes(b"gosat-data")
    (d1 / ".processed_done").write_text("1")
    (tmp_path / "check_h5.py").write_text("pass")
    (tmp_path / "weird.nc4").write_bytes(b"x")

    res = local_mod.scan_local_files(tmp_path, source="all")
    assert len(res.candidates) == 2
    assert {c.source for c in res.candidates} == {"oco2", "gosat2"}
    assert res.duplicates_skipped == 1
    assert res.conflicts == []
    assert "weird.nc4" in res.ignored


def test_scan_local_files_flags_conflicting_duplicate(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4").write_bytes(b"111")
    (tmp_path / "b" / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4").write_bytes(b"2222")

    res = local_mod.scan_local_files(tmp_path, source="oco2")
    assert res.candidates == []
    assert len(res.conflicts) == 1


def test_scan_local_files_flags_same_size_different_bytes_conflict(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4").write_bytes(b"111")
    (tmp_path / "b" / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4").write_bytes(b"222")

    res = local_mod.scan_local_files(tmp_path, source="oco2")
    assert res.candidates == []
    assert len(res.conflicts) == 1


def test_scan_local_files_filters_by_source_and_date(tmp_path):
    (tmp_path / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4").write_bytes(b"a")
    (tmp_path / "oco2_LtCO2_240101_B11210Ar_240918225510s.nc4").write_bytes(b"b")
    (tmp_path / "GOSAT2TFTS220210120_02SWFPV0220000018.h5").write_bytes(b"c")

    res = local_mod.scan_local_files(
        tmp_path, source="oco2", start=date(2023, 1, 1), end=date(2023, 12, 31)
    )
    assert len(res.candidates) == 1
    assert res.candidates[0].day == date(2023, 2, 1)


def test_ingest_local_dir_skips_registered_and_applies_limit(tmp_path, monkeypatch):
    f1 = tmp_path / "oco2_LtCO2_230201_B11210Ar_240918225510s.nc4"
    f2 = tmp_path / "oco2_LtCO2_230202_B11210Ar_240918225510s.nc4"
    f3 = tmp_path / "oco2_LtCO2_230203_B11210Ar_240918225510s.nc4"
    for f in (f1, f2, f3):
        f.write_bytes(b"x")

    monkeypatch.setattr(
        local_mod,
        "list_raw_files",
        lambda **kw: [
            SimpleNamespace(
                source="oco2",
                product="OCO2_L2_Lite_FP",
                version="v11.2r",
                file_name=f1.name,
                status="REGISTERED",
            )
        ],
    )
    called = []

    def fake_ingest(path, **kw):
        called.append(path.name)
        return IngestResult("REGISTERED", 1, True, True, "raw/x", "abc")

    monkeypatch.setattr(local_mod, "ingest_local_file", fake_ingest)
    summary = local_mod.ingest_local_dir(tmp_path, source="oco2", limit=1)
    assert summary.skipped_existing == 1
    assert summary.registered == 1
    assert called == [f2.name]
    assert summary.day_range_by_source() == {"oco2": (date(2023, 2, 1), date(2023, 2, 3))}


def test_ingest_local_dir_dry_run_does_not_call_ingest(tmp_path, monkeypatch):
    f1 = tmp_path / "GOSAT2TFTS220210120_02SWFPV0220000018.h5"
    f1.write_bytes(b"g")
    monkeypatch.setattr(local_mod, "list_raw_files", lambda **kw: [])

    def boom(*a, **kw):
        raise AssertionError("không được gọi khi dry_run=True")

    monkeypatch.setattr(local_mod, "ingest_local_file", boom)
    s = local_mod.ingest_local_dir(tmp_path, dry_run=True)
    assert s.dry_run and len(s.pending) == 1 and s.registered == 0
    assert "sẽ nạp" in s.format()


def test_scan_rejects_version_with_source_all(tmp_path):
    with pytest.raises(ValueError, match="version"):
        local_mod.scan_local_files(tmp_path, source="all", version="11.2r")
