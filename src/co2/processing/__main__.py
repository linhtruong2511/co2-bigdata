"""CLI xử lý M4: ``python -m co2.processing --start 2026-01-01 --end 2026-01-31 --workers 4``.

``--workers 0`` chạy tuần tự (gỡ lỗi). Mã thoát: 0 ổn; 1 có tệp lỗi.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from co2 import domain
from co2.processing.params import Params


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
        prog="python -m co2.processing", description=__doc__.split("\n")[0]
    )
    ap.add_argument("--start", type=date.fromisoformat, required=True)
    ap.add_argument("--end", type=date.fromisoformat, required=True)
    ap.add_argument("--workers", type=int, default=4, help="số worker Dask; 0 = tuần tự")
    ap.add_argument("--force", action="store_true", help="xử lý lại cả tệp đã xử lý")
    ap.add_argument("--no-soundings", action="store_true", help="không ghi Parquet sounding")
    ap.add_argument("--res", type=float, default=domain.GRID_RES_DEG)
    ap.add_argument("--source", choices=["oco2", "gosat2", "all"], default="oco2")
    ap.add_argument("--dashboard", default=None, help="vd :8787 (mặc định: tắt)")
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

    from co2.processing.pipeline import run

    client = None
    if a.workers > 0:
        from co2.processing.cluster import make_client

        client = make_client(a.workers, dashboard=a.dashboard)
    errors = 0
    try:
        if a.source == "oco2":  # mặc định: giữ nguyên lời gọi cũ (không truyền source)
            summaries = [
                run(
                    a.start,
                    a.end,
                    Params(res_deg=a.res),
                    client=client,
                    force=a.force,
                    write_soundings=not a.no_soundings,
                )
            ]
        else:
            sources = ("oco2", "gosat2") if a.source == "all" else (a.source,)
            summaries = [
                run(
                    a.start,
                    a.end,
                    Params(res_deg=a.res),
                    client=client,
                    force=a.force,
                    write_soundings=not a.no_soundings,
                    source=s,
                )
                for s in sources
            ]
    finally:
        if client is not None:
            from co2.processing.cluster import close_client

            close_client(client)
    for summary in summaries:
        print(summary.format())
        errors += summary.n_errors
    return 1 if errors else 0


if __name__ == "__main__":  # bắt buộc trên Windows (spawn)
    sys.exit(main())
