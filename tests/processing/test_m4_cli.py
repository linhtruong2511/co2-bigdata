"""CLI `python -m co2.processing`: tham số, mã thoát, và dọn cluster (run/Dask được thay bằng giả)."""

from __future__ import annotations

import subprocess
import sys
from datetime import date

import pytest

from co2 import domain
from co2.processing import __main__ as cli
from co2.processing import auxiliary as aux
from co2.processing import cluster, pipeline
from co2.processing.pipeline import RunSummary


@pytest.fixture
def fake(monkeypatch):
    calls = {"run": [], "closed": [], "made": [], "aux": []}
    summary = RunSummary(date(2026, 1, 1), date(2026, 1, 3), "abc")
    aux_summary = aux.AuxSummary(date(2026, 1, 1), date(2026, 1, 3), "xyz")

    def run(start, end, params, **kw):
        calls["run"].append((start, end, params, kw))
        return summary

    def run_aux(start, end, params, **kw):
        calls["aux"].append((start, end, params, kw))
        return aux_summary

    monkeypatch.setattr(pipeline, "run", run)
    monkeypatch.setattr(aux, "run_aux", run_aux)
    monkeypatch.setattr(
        cluster, "make_client", lambda n, **kw: calls["made"].append((n, kw)) or "C"
    )
    monkeypatch.setattr(cluster, "close_client", lambda c: calls["closed"].append(c))
    monkeypatch.setattr(cli, "_load_env", lambda files: None)
    return calls, summary


def test_sequential_run_without_dask(fake):
    calls, _ = fake
    assert cli.main(["--start", "2026-01-01", "--end", "2026-01-03", "--workers", "0"]) == 0
    (start, end, params, kw) = calls["run"][0]
    assert (start, end) == (date(2026, 1, 1), date(2026, 1, 3)) and params.res_deg == 0.1
    assert kw == {"client": None, "force": False, "write_soundings": True}
    assert calls["made"] == [] and calls["closed"] == []


def test_workers_create_and_always_close_cluster(fake):
    calls, _ = fake
    cli.main(["--start", "2026-01-01", "--end", "2026-01-03", "--workers", "3", "--force",
              "--no-soundings", "--res", "0.5"])  # fmt: skip
    assert calls["made"][0][0] == 3 and calls["closed"] == ["C"]
    kw = calls["run"][0][3]
    assert kw["client"] == "C" and kw["force"] and not kw["write_soundings"]
    assert calls["run"][0][2].res_deg == 0.5


def test_cluster_closed_even_when_run_raises(fake, monkeypatch):
    calls, _ = fake

    def boom(*a, **k):
        raise RuntimeError("hỏng")

    monkeypatch.setattr(pipeline, "run", boom)
    with pytest.raises(RuntimeError):
        cli.main(["--start", "2026-01-01", "--end", "2026-01-03", "--workers", "2"])
    assert calls["closed"] == ["C"]


def test_exit_code_is_1_when_any_file_failed(fake):
    _, summary = fake
    summary.errors.append(("a.nc4", "lỗi"))
    assert cli.main(["--start", "2026-01-01", "--end", "2026-01-03", "--workers", "0"]) == 1


def test_m4_cli_supports_source_all(fake):
    calls, summary = fake
    summary.errors.append(("a.nc4", "lỗi"))  # lỗi của mọi nguồn phải được cộng dồn
    rc = cli.main(
        ["--start", "2023-02-01", "--end", "2023-02-02", "--workers", "0", "--source", "all"]
    )
    assert rc == 1
    assert [c[3].get("source") for c in calls["run"]] == list(domain.SOUNDING_SOURCES)
    assert len(calls["aux"]) == 1  # "all" gồm cả ERA5 (lưới phụ trợ)


def test_m4_cli_all_exit_0_when_no_errors(fake):
    calls, _ = fake
    assert cli.main(["--start", "2023-02-01", "--end", "2023-02-02", "--workers", "0",
                     "--source", "all"]) == 0  # fmt: skip
    assert len(calls["run"]) == len(domain.SOUNDING_SOURCES) and len(calls["aux"]) == 1


def test_m4_cli_gosat2(fake):
    calls, _ = fake
    cli.main(
        ["--start", "2023-02-01", "--end", "2023-02-02", "--workers", "0", "--source", "gosat2"]
    )
    assert len(calls["run"]) == 1 and calls["run"][0][3]["source"] == "gosat2"


@pytest.mark.parametrize("source", ["acos", "oco3"])
def test_m4_cli_new_satellite_sources(fake, source):
    calls, _ = fake
    cli.main(["--start", "2023-02-01", "--end", "2023-02-02", "--workers", "0", "--source", source])
    assert [c[3]["source"] for c in calls["run"]] == [source] and calls["aux"] == []


def test_m4_cli_era5_runs_aux_regrid_only(fake):
    calls, _ = fake
    rc = cli.main(["--start", "2026-01-01", "--end", "2026-01-03", "--workers", "0",
                   "--source", "era5", "--res", "0.5", "--force"])  # fmt: skip
    assert rc == 0 and calls["run"] == []
    (start, end, params, kw) = calls["aux"][0]
    assert (start, end) == (date(2026, 1, 1), date(2026, 1, 3))
    assert params.res_deg == 0.5 and kw == {"client": None, "force": True}


def test_m4_cli_era5_errors_give_exit_1(fake, monkeypatch):
    bad = aux.AuxSummary(date(2026, 1, 1), date(2026, 1, 3), "xyz")
    bad.errors.append(("era5_sl_20260101.nc", "lỗi"))
    monkeypatch.setattr(aux, "run_aux", lambda *a, **k: bad)
    assert cli.main(["--start", "2026-01-01", "--end", "2026-01-03", "--workers", "0",
                     "--source", "era5"]) == 1  # fmt: skip


def test_start_and_end_are_required():
    with pytest.raises(SystemExit) as e:
        cli.main(["--start", "2026-01-01"])
    assert e.value.code == 2


def test_module_runs_and_shows_help():
    r = subprocess.run(
        [sys.executable, "-m", "co2.processing", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert r.returncode == 0 and "--workers" in r.stdout


def test_run_summary_format_lists_errors():
    s = RunSummary(date(2026, 1, 1), date(2026, 1, 3), "abc", n_files=3, ok=2, skipped=0)
    s.errors.append(("x.nc4", "ChecksumMismatch: lệch"))
    text = s.format()
    assert "3 tệp" in text and "OK 2" in text and "x.nc4" in text and "ChecksumMismatch" in text
