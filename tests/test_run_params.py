"""`co2.run_params`: luật kiểm tham số run, dùng chung cho DAG (qua `orchestration`) và API."""

from __future__ import annotations

from datetime import date

import pytest

from co2 import domain, run_params
from co2.run_params import ParamError


def test_parse_day():
    assert run_params.parse_day(None, "start") is None
    assert run_params.parse_day("", "start") is None
    assert run_params.parse_day("2026-01-05", "start") == date(2026, 1, 5)
    assert run_params.parse_day(date(2026, 1, 5), "start") == date(2026, 1, 5)


@pytest.mark.parametrize("bad", ["05/01/2026", "2026-13-01", "abc", "2026-1-5x"])
def test_parse_day_invalid(bad):
    with pytest.raises(ParamError, match="start"):
        run_params.parse_day(bad, "start")


@pytest.mark.parametrize("ok", [0, 7, run_params.MAX_LOOKBACK_DAYS, "7"])
def test_lookback_days_ok(ok):
    assert run_params.check_lookback_days(ok) == int(ok)


@pytest.mark.parametrize(
    "bad", [-1, run_params.MAX_LOOKBACK_DAYS + 1, True, False, 7.5, "abc", None, [7]]
)
def test_lookback_days_invalid(bad):
    with pytest.raises(ParamError, match="lookback_days"):
        run_params.check_lookback_days(bad)


def test_ingest_window():
    assert run_params.check_ingest_window(None, None) == (None, None)
    assert run_params.check_ingest_window("2026-01-01", None) == (date(2026, 1, 1), None)
    assert run_params.check_ingest_window("2026-01-01", "2026-01-01")[1] == date(2026, 1, 1)
    with pytest.raises(ParamError, match="sau end"):
        run_params.check_ingest_window("2026-02-01", "2026-01-01")


def test_process_window_defaults():
    today = date(2026, 12, 7)
    assert run_params.resolve_process_window(None, None, today=today) == (domain.TIME_START, today)
    assert run_params.resolve_process_window("2026-09-01", None, today=today) == (
        date(2026, 9, 1),
        today,
    )


def test_process_force_requires_start():
    with pytest.raises(ParamError, match="force"):
        run_params.resolve_process_window(None, None, force=True)
    with pytest.raises(ParamError, match="force"):
        run_params.resolve_process_window(None, "2026-09-30", force=True)
    s, _ = run_params.resolve_process_window(
        "2026-09-01", None, force=True, today=date(2026, 12, 7)
    )
    assert s == date(2026, 9, 1)


def test_process_start_after_end():
    with pytest.raises(ParamError, match="sau end"):
        run_params.resolve_process_window("2026-02-01", "2026-01-01")
    # start mặc định (TIME_START) cũng phải <= end
    with pytest.raises(ParamError, match="sau end"):
        run_params.resolve_process_window(None, "2000-01-01")


def test_check_ingest_source():
    from co2 import run_params as rp

    assert rp.check_ingest_source(None) == rp.check_ingest_source("") == "oco2"
    for src in ("oco2", "gosat2", "acos", "oco3", "era5"):
        assert rp.check_ingest_source(src) == src
    for bad in ("all", "OCO2", "modis", 1, ["oco2"]):
        with pytest.raises(rp.ParamError, match="source"):
            rp.check_ingest_source(bad)


def test_check_process_source_accepts_all_and_every_source():
    from co2 import run_params as rp

    assert rp.check_process_source(None) == rp.check_process_source("") == "all"
    for src in ("all", "oco2", "gosat2", "acos", "oco3", "era5"):
        assert rp.check_process_source(src) == src
    for bad in ("modis", "ALL", 0):
        with pytest.raises(rp.ParamError, match="source"):
            rp.check_process_source(bad)
