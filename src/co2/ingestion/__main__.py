"""CLI thu nhận OCO-2: ``python -m co2.ingestion [tùy chọn]``.

  python -m co2.ingestion                                  # tăng dần từ watermark
  python -m co2.ingestion --start 2026-09-01 --end 2026-09-03   # backfill
  python -m co2.ingestion --dry-run                        # chỉ liệt kê tệp sẽ tải

Mã thoát: 0 ổn; 1 có tệp REJECTED/lỗi (hoặc tìm kiếm thất bại); 2 lỗi xác thực (hoặc sai tham số dòng lệnh);
3 chưa có watermark mà không truyền --start.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from co2.ingestion.errors import IngestionError, NoWatermarkError
from co2.ingestion.pipeline import DEFAULT_LOOKBACK_DAYS, run_ingest


def _load_env(files: list[Path]) -> None:
    """Nạp .env (nếu có python-dotenv); biến đã có trong môi trường không bị ghi đè."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for f in files:
        if f.exists():
            load_dotenv(f, override=False)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m co2.ingestion", description=__doc__.split("\n")[0])
    ap.add_argument("--start", type=date.fromisoformat, help="ngày bắt đầu (YYYY-MM-DD): backfill")
    ap.add_argument("--end", type=date.fromisoformat, help="ngày kết thúc (mặc định: hôm nay UTC)")
    ap.add_argument(
        "--lookback-days",
        type=int,
        default=DEFAULT_LOOKBACK_DAYS,
        help="(tăng dần) lùi bao nhiêu ngày so với watermark [%(default)s]",
    )
    ap.add_argument("--dry-run", action="store_true", help="chỉ tìm kiếm, không tải/đăng ký")
    ap.add_argument(
        "--retry-rejected", action="store_true", help="tải lại cả tệp đã bị REJECTED trước đó"
    )
    ap.add_argument(
        "--env-file",
        type=Path,
        action="append",
        help="nạp thêm tệp .env (mặc định: .env, deploy/.env)",
    )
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
    try:
        summary = run_ingest(
            start=a.start,
            end=a.end,
            lookback_days=a.lookback_days,
            dry_run=a.dry_run,
            retry_rejected=a.retry_rejected,
        )
    except NoWatermarkError as e:
        print(f"LỖI: {e}", file=sys.stderr)
        return 3
    except IngestionError as e:  # tìm kiếm thất bại (hết retry / lỗi vĩnh viễn)
        print(f"LỖI: {e}", file=sys.stderr)
        return 1
    print(summary.format())
    return summary.exit_code


if __name__ == "__main__":
    sys.exit(main())
