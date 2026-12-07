"""Chạy API: ``python -m co2.api [--host 127.0.0.1] [--port 8000] [--reload]``.

Tạo người dùng đầu tiên: ``python -m co2.api create-user --username <tên>`` (hỏi mật khẩu ẩn).

Đọc cấu hình từ biến môi trường (Postgres/S3 như các CLI khác, thêm `API_*`, xem `config.py`);
nếu cài `python-dotenv` thì nạp thêm `.env` và `deploy/.env` (không ghi đè biến đã có).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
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


async def _create_user(username: str, password: str) -> str:
    from co2.api import security, users
    from co2.api.db import make_async_engine, make_sessionmaker

    password_hash = security.hash_password(password)
    engine = make_async_engine()
    try:
        async with make_sessionmaker(engine)() as session:
            user = await users.create(session, username, password_hash)
            return user.username
    finally:
        await engine.dispose()


def create_user_main(argv: list[str]) -> int:
    """`create-user`: mật khẩu chỉ nhập qua prompt ẩn (không nhận qua tham số dòng lệnh vì sẽ lộ
    trong lịch sử shell và danh sách tiến trình). Trong Docker: `docker compose exec -it api ...`."""
    ap = argparse.ArgumentParser(
        prog="python -m co2.api create-user", description="Tạo người dùng đăng nhập"
    )
    ap.add_argument("--username", required=True)
    ap.add_argument("--env-file", type=Path, action="append")
    a = ap.parse_args(argv)
    _load_env(a.env_file or [Path(".env"), Path("deploy/.env")])

    from co2.api import security, users
    from co2.storage.config import ConfigError

    try:
        username = users.normalize_username(a.username)
        password = getpass.getpass("Mật khẩu: ")
        if password != getpass.getpass("Nhập lại mật khẩu: "):
            print("Hai lần nhập mật khẩu không khớp.", file=sys.stderr)
            return 1
        security.validate_password(password)
        created = asyncio.run(_create_user(username, password))
    except (users.InvalidUsername, security.WeakPassword, ConfigError) as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 1
    except users.UserExists:
        print(f"Lỗi: tên đăng nhập {username!r} đã tồn tại.", file=sys.stderr)
        return 1
    print(f"Đã tạo người dùng {created!r}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "create-user":
        return create_user_main(argv[1:])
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
