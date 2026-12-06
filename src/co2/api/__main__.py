"""Chạy API: ``python -m co2.api [--host 127.0.0.1] [--port 8000] [--reload]``.

Đọc cấu hình từ biến môi trường (Postgres/S3 như các CLI khác, thêm `API_*`, xem `config.py`);
nếu cài `python-dotenv` thì nạp thêm `.env` và `deploy/.env` (không ghi đè biến đã có).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _load_env(files: list[Path]) -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for f in files:
        if f.exists():
            load_dotenv(f, override=False)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m co2.api", description=__doc__.split("\n")[0])
    # Mặc định chỉ lắng nghe local; Docker đặt --host 0.0.0.0 (cổng được bind 127.0.0.1 ở Compose)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--reload", action="store_true", help="tự khởi động lại khi sửa mã (dev)")
    ap.add_argument("--log-level", default="info")
    ap.add_argument(
        "--env-file", type=Path, action="append", help="tệp .env (mặc định: .env, deploy/.env)"
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    _load_env(a.env_file or [Path(".env"), Path("deploy/.env")])

    import uvicorn

    # factory=True: uvicorn gọi create_app() trong tiến trình phục vụ (cần cho --reload)
    uvicorn.run(
        "co2.api.app:create_app",
        factory=True,
        host=a.host,
        port=a.port,
        reload=a.reload,
        log_level=a.log_level,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
