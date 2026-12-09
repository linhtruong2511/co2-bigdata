"""CLI thu nhận: ``python -m co2.ingestion [--source oco2|gosat2|acos|oco3|era5] [tùy chọn]``.

  python -m co2.ingestion                                  # OCO-2, tăng dần từ watermark
  python -m co2.ingestion --source oco3 --start 2026-09-01 --end 2026-09-03   # nguồn khác
  python -m co2.ingestion --start 2026-09-01 --end 2026-09-03   # backfill
  python -m co2.ingestion --dry-run                        # chỉ liệt kê tệp sẽ tải
  python -m co2.ingestion local --src D:/data/carbon       # nhập thư mục cục bộ (xem local --help)

Mã thoát: 0 ổn; 1 có tệp REJECTED/lỗi (hoặc tìm kiếm thất bại); 2 lỗi xác thực (hoặc sai tham số dòng lệnh);
3 chưa có watermark mà không truyền --start.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from co2 import domain
from co2.domain import SOUNDING_SOURCES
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
    ap.add_argument(
        "--source",
        choices=list(domain.SOURCES),
        default=domain.OCO2_SOURCE,
        help="nguồn dữ liệu [%(default)s]; mỗi nguồn có watermark riêng",
    )
    ap.add_argument(
        "--version",
        help="phiên bản sản phẩm (chỉ GOSAT-2 chọn được: 0220|0221|0230; mặc định theo nguồn)",
    )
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
        help="nạp thêm tệp .env (mặc định: .env)",
    )
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap


def build_local_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m co2.ingestion local",
        description="Nhập tệp OCO-2/OCO-3/ACOS (.nc4) và GOSAT-2 (.h5) từ thư mục cục bộ vào RAW + raw_files",
    )
    ap.add_argument("--src", type=Path, required=True, help="thư mục chứa tệp (quét đệ quy)")
    ap.add_argument("--source", choices=["all", *SOUNDING_SOURCES], default="all")
    ap.add_argument("--start", type=date.fromisoformat, help="chỉ nhận tệp có ngày >= (YYYY-MM-DD)")
    ap.add_argument("--end", type=date.fromisoformat, help="chỉ nhận tệp có ngày <= (YYYY-MM-DD)")
    ap.add_argument("--limit", type=int, help="tối đa N tệp mới (áp dụng sau khi bỏ tệp đã có)")
    ap.add_argument(
        "--version", help="ghi đè phiên bản (chỉ khi chọn một nguồn, không dùng với all)"
    )
    ap.add_argument("--dry-run", action="store_true", help="chỉ liệt kê, không chạm S3/DB")
    ap.add_argument(
        "--retry-rejected", action="store_true", help="nạp lại cả tệp đã bị REJECTED trước đó"
    )
    ap.add_argument(
        "--process",
        action="store_true",
        help="sau khi nạp, chạy M4 (lưới ngày + tháng) cho khoảng ngày đã quét",
    )
    ap.add_argument(
        "--workers", type=int, default=0, help="(--process) số worker Dask; 0 = tuần tự"
    )
    ap.add_argument("--dask-address", help="(--process) địa chỉ Dask scheduler có sẵn")
    ap.add_argument("--env-file", type=Path, action="append", help="nạp thêm tệp .env")
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap


def _run_processing(day_ranges: dict, *, workers: int, dask_address: str | None) -> int:
    """Chạy M4 cho từng nguồn. Nạp ``co2.processing`` tại đây (không import khi nạp module)."""
    from co2.processing.monthly import run_monthly
    from co2.processing.params import Params
    from co2.processing.pipeline import run

    client = None
    own_cluster = False
    if dask_address:
        from dask.distributed import Client

        client = Client(dask_address)
    elif workers > 0:
        from co2.processing.cluster import make_client

        client = make_client(workers)
        own_cluster = True
    errors = 0
    try:
        for src_name, (d_min, d_max) in day_ranges.items():
            summary = run(d_min, d_max, Params(), client=client, source=src_name)
            print(summary.format())
            errors += summary.n_errors
            # không có ngày OK → có thể chưa có lưới ngày (tránh FileNotFoundError)
            if not summary.ok_days:
                continue
            for year, month in sorted({(d.year, d.month) for d in summary.ok_days}):
                first = date(year, month, 1)
                monthly = run_monthly(first, first, Params(), source=src_name)
                print(monthly.format())
    finally:
        if own_cluster:
            from co2.processing.cluster import close_client

            close_client(client)
        elif client is not None:
            client.close()
    return 1 if errors else 0


def _main_local(argv: list[str]) -> int:
    a = build_local_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    _load_env(a.env_file or [Path(".env")])
    from co2.ingestion import local  # nhẹ: không kéo processing/h5py

    try:
        summary = local.ingest_local_dir(
            a.src,
            source=a.source,
            start=a.start,
            end=a.end,
            limit=a.limit,
            version=a.version,
            dry_run=a.dry_run,
            retry_rejected=a.retry_rejected,
        )
    except ValueError as e:  # sai tham số (thư mục không có, version với --source all...)
        print(f"LỖI: {e}", file=sys.stderr)
        return 2
    print(summary.format())
    code = summary.exit_code
    ranges = summary.day_range_by_source()
    if a.process and not a.dry_run and ranges:
        code = max(code, _run_processing(ranges, workers=a.workers, dask_address=a.dask_address))
    return code


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    argv_list = list(sys.argv[1:] if argv is None else argv)
    if argv_list[:1] == ["local"]:
        return _main_local(argv_list[1:])
    a = build_parser().parse_args(argv_list)
    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    _load_env(a.env_file or [Path(".env")])
    try:
        summary = run_ingest(
            source=a.source,
            version=a.version,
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
    except ValueError as e:  # sai tham số (start sau end, version không hợp lệ với nguồn...)
        print(f"LỖI: {e}", file=sys.stderr)
        return 2
    print(summary.format())
    return summary.exit_code


if __name__ == "__main__":
    sys.exit(main())
