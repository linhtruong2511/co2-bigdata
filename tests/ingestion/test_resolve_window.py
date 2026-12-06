"""`resolve_window`: chọn khoảng ngày cho thu nhận tăng dần/backfill (hàm thuần)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from co2.ingestion import NoWatermarkError, resolve_window

TODAY = date(2026, 9, 10)


def test_resolve_incremental_uses_watermark_minus_lookback():
    wm = datetime(2026, 9, 5, 23, 30, tzinfo=UTC)
    assert resolve_window(start=None, end=None, watermark=wm, lookback_days=7, today=TODAY) == (
        date(2026, 8, 29),
        TODAY,
        "incremental",
    )


def test_resolve_backfill_ignores_watermark_and_lookback():
    wm = datetime(2026, 9, 5, tzinfo=UTC)
    got = resolve_window(
        start=date(2026, 1, 1), end=date(2026, 1, 3), watermark=wm, lookback_days=7, today=TODAY
    )
    assert got == (date(2026, 1, 1), date(2026, 1, 3), "backfill")


def test_resolve_backfill_without_end_goes_to_today():
    assert resolve_window(
        start=date(2026, 9, 1), end=None, watermark=None, lookback_days=7, today=TODAY
    ) == (date(2026, 9, 1), TODAY, "backfill")


def test_resolve_incremental_without_watermark_raises():
    with pytest.raises(NoWatermarkError):
        resolve_window(start=None, end=None, watermark=None, lookback_days=7, today=TODAY)


def test_resolve_start_after_end_raises():
    with pytest.raises(ValueError, match="sau end"):
        resolve_window(
            start=date(2026, 9, 9),
            end=date(2026, 9, 1),
            watermark=None,
            lookback_days=7,
            today=TODAY,
        )
