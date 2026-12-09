"""M4.5 (phần tháng): tổng hợp lưới ngày thành lưới tháng ``xco2_monthly_<res>.zarr``.

Đọc lưới ngày đã có trong ``processed/grid/`` (không đọc lại RAW), gộp bằng ``gridding.aggregate``
(trung bình có trọng số ``n_obs``, độ lệch chuẩn gộp, tổng ``n_obs``, ``n_days`` mỗi ô) và ghi mỗi
tháng một chunk. Chạy lại một tháng chỉ ghi đè đúng tháng đó (idempotent).

Chạy sau khi lưới ngày của các tháng cần thiết đã xử lý xong::

    python -m co2.processing.monthly --start 2026-01-01 --end 2026-01-31

Tháng mà lưới ngày chưa có dữ liệu nào thì bị bỏ qua (không ghi chunk rỗng). Tháng chưa xử lý đủ
ngày vẫn được ghi, nhưng ``MonthResult.days_with_data`` cho biết số ngày thực sự có dữ liệu; hãy chạy
lại sau khi xử lý nốt các ngày còn thiếu.
"""

from __future__ import annotations

import argparse
import calendar
import logging
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from co2 import domain
from co2.processing import gridding
from co2.processing.params import Params
from co2.processing.writer import (
    DEFAULT_LAYOUT,
    MONTHLY_VARIABLES,
    Layout,
    init_monthly_store,
    write_grid_month,
)
from co2.storage import zarr_io

log = logging.getLogger(__name__)


@dataclass
class MonthResult:
    year: int
    month: int
    written: bool
    days_with_data: int  # số ngày có ít nhất một sounding trong lưới ngày
    days_in_month: int
    n_obs: int = 0
    n_cells: int = 0  # số ô có dữ liệu trong tháng

    @property
    def label(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


@dataclass
class MonthlySummary:
    start: date
    end: date
    months: list[MonthResult] = field(default_factory=list)

    @property
    def written(self) -> int:
        return sum(m.written for m in self.months)

    def format(self) -> str:
        skipped = len(self.months) - self.written
        lines = [
            f"[m4-monthly] {self.start} → {self.end}: {len(self.months)} tháng, "
            + f"ghi {self.written}, bỏ qua {skipped} (không có dữ liệu ngày)"
        ]
        for m in self.months:
            if m.written:
                lines.append(
                    f"  {m.label}: {m.days_with_data}/{m.days_in_month} ngày có dữ liệu, "
                    f"n_obs={m.n_obs}, cells={m.n_cells}"
                )
            else:
                lines.append(f"  {m.label}: bỏ qua (lưới ngày chưa có dữ liệu)")
        return "\n".join(lines)


def months_in_range(start: date, end: date) -> list[tuple[int, int]]:
    """Các ``(năm, tháng)`` chứa ít nhất một ngày trong ``[start, end]``, tăng dần."""
    if end < start:
        raise ValueError(f"end {end} trước start {start}")
    idx = pd.period_range(start=start, end=end, freq="M")
    return [(p.year, p.month) for p in idx]


def aggregate_month(daily, year: int, month: int) -> tuple[dict[str, np.ndarray], int] | None:
    """Gộp các ngày của tháng từ lưới ngày ``daily`` (xarray, đã mở). Hàm gần-thuần: chỉ đọc.

    Trả ``({biến: mảng (lat, lon)}, số ngày có dữ liệu)`` hoặc ``None`` nếu tháng không có dữ liệu.
    Các mảng đã ép về dtype của store tháng.
    """
    last = calendar.monthrange(year, month)[1]
    ds = daily.sel(time=slice(f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{last:02d}"))
    ds = ds.load()  # một tháng ≈ vài chục MB ở lưới 0,1°
    days_with_data = int((ds["n_obs"] > 0).any(["lat", "lon"]).sum())
    if days_with_data == 0:
        return None
    agg = gridding.aggregate(ds)
    grids = {
        name: np.asarray(agg[name].values, dtype=np.dtype(dt))
        for name, dt in MONTHLY_VARIABLES.items()
    }
    return grids, days_with_data


def run_monthly(
    start: date,
    end: date,
    params: Params | None = None,
    *,
    source: str = domain.OCO2_SOURCE,
    version: str | None = None,
    layout: Layout = DEFAULT_LAYOUT,
) -> MonthlySummary:
    """Tổng hợp mọi tháng có ngày trong ``[start, end]`` từ lưới ngày sang lưới tháng của ``source``.

    ``version`` chỉ ghi vào ``attrs`` lúc tạo store tháng (``None`` → ``"multi"``).
    """
    params = params or Params()
    summary = MonthlySummary(start, end)

    daily_path = layout.grid_zarr(params.res_deg, source=source)
    if not zarr_io.store_exists(daily_path):
        raise FileNotFoundError(
            f"Chưa có lưới ngày {daily_path}; chạy `python -m co2.processing` trước"
        )
    monthly_path = init_monthly_store(params, source=source, version=version, layout=layout)
    log.info("lưới ngày: %s → lưới tháng: %s", daily_path, monthly_path)

    daily = zarr_io.open_grid(daily_path)
    try:
        for year, month in months_in_range(start, end):
            days_in_month = calendar.monthrange(year, month)[1]
            res = aggregate_month(daily, year, month)
            if res is None:
                summary.months.append(MonthResult(year, month, False, 0, days_in_month))
                log.info("%04d-%02d: bỏ qua, lưới ngày chưa có dữ liệu", year, month)
                continue
            grids, days_with_data = res
            write_grid_month(params, year, month, grids, source=source, layout=layout)
            m = MonthResult(
                year,
                month,
                True,
                days_with_data,
                days_in_month,
                n_obs=int(grids["n_obs"].sum()),
                n_cells=int((grids["n_obs"] > 0).sum()),
            )
            summary.months.append(m)
            log.info(
                "OK  %s %d/%d ngày có dữ liệu n_obs=%d cells=%d",
                m.label,
                m.days_with_data,
                m.days_in_month,
                m.n_obs,
                m.n_cells,
            )
    finally:
        daily.close()
    return summary


def _load_env(files: list[Path]) -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for f in files:
        if f.exists():
            load_dotenv(f, override=False)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m co2.processing.monthly", description=__doc__.split("\n")[0]
    )
    ap.add_argument("--start", type=date.fromisoformat, required=True)
    ap.add_argument("--end", type=date.fromisoformat, required=True)
    ap.add_argument("--res", type=float, default=domain.GRID_RES_DEG)
    ap.add_argument("--source", choices=["oco2", "gosat2", "all"], default="oco2")
    ap.add_argument("--env-file", type=Path, action="append")
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    a = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    _load_env(a.env_file or [Path(".env"), Path("deploy/.env")])
    sources = ("oco2", "gosat2") if a.source == "all" else (a.source,)
    for src in sources:
        try:
            summary = run_monthly(a.start, a.end, Params(res_deg=a.res), source=src)
        except FileNotFoundError:
            if a.source != "all":
                raise
            print(f"[m4-monthly] {src}: chưa có lưới ngày, bỏ qua")  # nguồn chưa xử lý lần nào
            continue
        print(summary.format())
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["MonthResult", "MonthlySummary", "aggregate_month", "months_in_range", "run_monthly"]
