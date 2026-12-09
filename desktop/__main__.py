"""Điểm vào ứng dụng Desktop: ``python -m desktop [--repo <thư_mục>]``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m desktop",
        description="Bộ cài đặt & khởi chạy nhanh CO2 Spatiotemporal Platform (Windows)",
    )
    ap.add_argument(
        "--repo",
        type=Path,
        default=None,
        help="Thư mục gốc dự án chứa deploy/docker-compose.yml",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from desktop.ui.app import run_gui

    return run_gui(initial_repo=args.repo)


if __name__ == "__main__":
    sys.exit(main())
