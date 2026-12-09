"""CLI `python -m co2.ingestion`: phân tích tham số và mã thoát (run_ingest được thay bằng giả)."""

from __future__ import annotations

import subprocess
import sys
from datetime import date

import pytest

from co2.ingestion import __main__ as cli
from co2.ingestion.errors import DownloadError, NoWatermarkError
from co2.ingestion.pipeline import IngestSummary


@pytest.fixture
def fake_run(monkeypatch):
    calls = []
    result = {"value": IngestSummary(date(2026, 1, 1), date(2026, 1, 2), "backfill")}

    def run(**kw):
        calls.append(kw)
        if isinstance(result["value"], Exception):
            raise result["value"]
        return result["value"]

    monkeypatch.setattr(cli, "run_ingest", run)
    monkeypatch.setattr(cli, "_load_env", lambda files: None)
    return calls, result


def test_passes_arguments_through(fake_run):
    calls, _ = fake_run
    rc = cli.main(
        [
            "--start",
            "2026-09-01",
            "--end",
            "2026-09-03",
            "--lookback-days",
            "3",
            "--dry-run",
            "--retry-rejected",
        ]
    )
    assert rc == 0
    assert calls == [
        {
            "source": "oco2",  # mặc định giữ hành vi cũ
            "version": None,
            "start": date(2026, 9, 1),
            "end": date(2026, 9, 3),
            "lookback_days": 3,
            "dry_run": True,
            "retry_rejected": True,
        }
    ]


@pytest.mark.parametrize("source", ["gosat2", "acos", "oco3", "era5"])
def test_source_option_is_passed_through(fake_run, source):
    calls, _ = fake_run
    assert cli.main(["--source", source, "--start", "2026-09-01"]) == 0
    assert calls[0]["source"] == source


def test_unknown_source_is_usage_error(fake_run):
    with pytest.raises(SystemExit) as e:
        cli.main(["--source", "modis"])
    assert e.value.code == 2


def test_version_option_is_passed_through_and_bad_params_exit_2(fake_run):
    calls, result = fake_run
    cli.main(["--source", "gosat2", "--version", "0220", "--start", "2026-09-01"])
    assert calls[0]["version"] == "0220"
    result["value"] = ValueError("phiên bản gắn với concept_id")
    assert cli.main(["--source", "oco3", "--version", "9r"]) == 2


def test_defaults_are_incremental(fake_run):
    calls, _ = fake_run
    cli.main([])
    assert calls[0]["start"] is None and calls[0]["end"] is None
    assert calls[0]["lookback_days"] == 7 and not calls[0]["dry_run"]


def test_exit_codes(fake_run):
    _, result = fake_run
    s = result["value"]
    assert cli.main([]) == 0
    s.failed.append(("a.nc4", "lỗi"))
    assert cli.main([]) == 1
    s.auth_error = "sai"
    assert cli.main([]) == 2
    result["value"] = NoWatermarkError("chưa có mốc")
    assert cli.main([]) == 3
    result["value"] = DownloadError("tìm kiếm hỏng")
    assert cli.main([]) == 1


def test_bad_date_is_usage_error(fake_run):
    with pytest.raises(SystemExit) as e:
        cli.main(["--start", "không-phải-ngày"])
    assert e.value.code == 2


def test_module_runs_and_shows_help():
    r = subprocess.run(
        [sys.executable, "-m", "co2.ingestion", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert r.returncode == 0 and "--dry-run" in r.stdout


def test_local_subcommand_parses_and_runs(tmp_path, monkeypatch):
    from co2.ingestion import local as local_mod

    src = tmp_path / "carbon"
    src.mkdir()
    captured = {}

    def fake_local_dir(src_dir, **kw):
        captured["src"] = src_dir
        captured["kw"] = kw
        return local_mod.LocalIngestSummary(src_dir=src_dir, dry_run=kw["dry_run"])

    monkeypatch.setattr(cli, "_load_env", lambda files: None)
    monkeypatch.setattr(local_mod, "ingest_local_dir", fake_local_dir)
    rc = cli.main(["local", "--src", str(src), "--source", "gosat2", "--limit", "5", "--dry-run"])
    assert rc == 0
    assert captured["src"] == src
    assert captured["kw"]["source"] == "gosat2"
    assert captured["kw"]["limit"] == 5
    assert captured["kw"]["dry_run"] is True


def test_local_subcommand_help_works():
    r = subprocess.run(
        [sys.executable, "-m", "co2.ingestion", "local", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert r.returncode == 0 and "--src" in r.stdout and "--process" in r.stdout
