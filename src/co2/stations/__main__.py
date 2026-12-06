"""CLI dữ liệu trạm: ``python -m co2.stations <ingest|process> [tùy chọn]``.

  python -m co2.stations ingest --src stations --batch v1   # CSV → RAW + raw_files
  python -m co2.stations process --batch v1                 # RAW → Parquet + bảng stations
  python -m co2.stations process --batch v1 --force         # xử lý lại (đổi quy tắc/code)

Mã thoát: 0 ổn; 1 có tệp lỗi; 2 sai tham số (kể cả thư mục nguồn không tồn tại).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from co2.stations.ingest import ingest_stations
from co2.stations.process import process_stations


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
    ap = argparse.ArgumentParser(prog="python -m co2.stations", description=__doc__.split("\n")[0])
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument(
        "--env-file",
        type=Path,
        action="append",
        help="nạp thêm tệp .env (mặc định: .env, deploy/.env)",
    )
    sub = ap.add_subparsers(dest="command", required=True)

    ing = sub.add_parser("ingest", help="CSV cục bộ → RAW bất biến + raw_files")
    ing.add_argument("--src", type=Path, required=True, help="thư mục chứa các CSV trạm")
    ing.add_argument("--batch", default="v1", help="mã batch (vd v1) [%(default)s]")

    proc = sub.add_parser("process", help="RAW → Parquet số đo + bảng stations")
    proc.add_argument("--batch", default="v1", help="mã batch (vd v1) [%(default)s]")
    proc.add_argument("--force", action="store_true", help="xử lý lại cả tệp đã xử lý")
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
    if a.command == "ingest":
        if not a.src.is_dir():
            print(f"LỖI: không phải thư mục: {a.src}", file=sys.stderr)
            return 2
        summary = ingest_stations(a.src, batch=a.batch)
    else:
        summary = process_stations(batch=a.batch, force=a.force)
    print(summary.format())
    return summary.exit_code


if __name__ == "__main__":
    sys.exit(main())
