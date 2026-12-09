"""Chạy API: ``python -m co2.api [--host 127.0.0.1] [--port 8000] [--reload]``.

Tạo người dùng đầu tiên: ``python -m co2.api create-user --username <tên>`` (hỏi mật khẩu ẩn;
``--password-stdin`` đọc mật khẩu một dòng từ stdin cho ứng dụng gọi tự động, không bao giờ qua argv).
Kiểm tra đã có người dùng hoạt động chưa: ``python -m co2.api has-users`` (mã thoát 0 có, 1 chưa, 2 lỗi).
Quên mật khẩu (kể cả người dùng hoạt động duy nhất): ``python -m co2.api reset-password --username <tên>``.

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


def _read_password_stdin() -> str:
    """Đọc đúng một dòng mật khẩu từ stdin (chỉ bỏ ký tự xuống dòng cuối), rồi kiểm độ mạnh.
    Không hỏi nhập lại: người gọi (ứng dụng Desktop) đã tự xác nhận hai lần."""
    from co2.api import security

    password = sys.stdin.readline().rstrip("\r\n")
    security.validate_password(password)  # WeakPassword do người gọi bắt
    return password


def _prompt_new_password() -> str | None:
    """Hỏi hai lần bằng prompt ẩn rồi kiểm độ mạnh; ``None`` (đã in lý do) nếu không khớp/yếu.
    Mật khẩu không bao giờ nhận qua tham số dòng lệnh: sẽ lộ trong lịch sử shell và danh sách tiến trình."""
    from co2.api import security

    password = getpass.getpass("Mật khẩu: ")
    if password != getpass.getpass("Nhập lại mật khẩu: "):
        print("Hai lần nhập mật khẩu không khớp.", file=sys.stderr)
        return None
    security.validate_password(password)  # WeakPassword do người gọi bắt
    return password


async def _reset_password(username: str, password: str) -> bool:
    from co2.api import security, users
    from co2.api.db import make_async_engine, make_sessionmaker

    password_hash = security.hash_password(password)
    engine = make_async_engine()
    try:
        async with make_sessionmaker(engine)() as session:
            user = await users.get_by_username(session, username)
            if user is None:
                return False
            return await users.set_password(session, user.id, password_hash)
    finally:
        await engine.dispose()


def reset_password_main(argv: list[str]) -> int:
    """`reset-password`: đặt lại mật khẩu của một người dùng đã có, chạy trực tiếp trên CSDL nên không cần
    đăng nhập (đó là cả ý nghĩa: cứu khi quên mật khẩu của người dùng duy nhất). Ai chạy được lệnh này
    trong container/máy chủ đã có quyền ghi CSDL. **Không** vô hiệu các token đang dùng (không có thu hồi;
    hết hạn theo `API_TOKEN_TTL_MINUTES`) và không mở khóa tài khoản."""
    ap = argparse.ArgumentParser(
        prog="python -m co2.api reset-password", description="Đặt lại mật khẩu người dùng"
    )
    ap.add_argument("--username", required=True)
    ap.add_argument("--env-file", type=Path, action="append")
    a = ap.parse_args(argv)
    _load_env(a.env_file or [Path(".env"), Path("deploy/.env")])

    from co2.api import security, users
    from co2.storage.config import ConfigError

    try:
        username = users.normalize_username(a.username)
        password = _prompt_new_password()
        if password is None:
            return 1
        found = asyncio.run(_reset_password(username, password))
    except (users.InvalidUsername, security.WeakPassword, ConfigError) as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 1
    if not found:
        print(f"Lỗi: không có người dùng {username!r}.", file=sys.stderr)
        return 1
    print(f"Đã đặt lại mật khẩu của {username!r}.")
    return 0


def create_user_main(argv: list[str]) -> int:
    """`create-user`: mật khẩu chỉ nhập qua prompt ẩn (không nhận qua tham số dòng lệnh vì sẽ lộ
    trong lịch sử shell và danh sách tiến trình). Trong Docker: `docker compose exec -it api ...`.
    `--password-stdin` đọc mật khẩu từ stdin (`docker compose exec -T api ...`)."""
    # allow_abbrev=False: nếu không, `--password` sẽ lặng lẽ được hiểu là viết tắt của `--password-stdin`
    ap = argparse.ArgumentParser(
        prog="python -m co2.api create-user",
        description="Tạo người dùng đăng nhập",
        allow_abbrev=False,
    )
    ap.add_argument("--username", required=True)
    ap.add_argument(
        "--password-stdin",
        action="store_true",
        help="đọc mật khẩu (một dòng) từ stdin thay vì hỏi bằng prompt ẩn",
    )
    ap.add_argument("--env-file", type=Path, action="append")
    a = ap.parse_args(argv)
    _load_env(a.env_file or [Path(".env"), Path("deploy/.env")])

    from co2.api import security, users
    from co2.storage.config import ConfigError

    try:
        username = users.normalize_username(a.username)
        password = _read_password_stdin() if a.password_stdin else _prompt_new_password()
        if password is None:
            return 1
        created = asyncio.run(_create_user(username, password))
    except (users.InvalidUsername, security.WeakPassword, ConfigError) as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 1
    except users.UserExists:
        print(f"Lỗi: tên đăng nhập {username!r} đã tồn tại.", file=sys.stderr)
        return 1
    print(f"Đã tạo người dùng {created!r}.")
    return 0


async def _has_active_users() -> bool:
    from co2.api import users
    from co2.api.db import make_async_engine, make_sessionmaker

    engine = make_async_engine()
    try:
        async with make_sessionmaker(engine)() as session:
            return await users.has_active(session)
    finally:
        await engine.dispose()


def has_users_main(argv: list[str]) -> int:
    """`has-users`: in `1` và thoát 0 nếu có ít nhất một người dùng hoạt động, in `0` và thoát 1 nếu chưa
    có; thoát 2 (lý do ở stderr, không in gì ở stdout) nếu lỗi cấu hình/CSDL, kể cả chưa chạy migration."""
    ap = argparse.ArgumentParser(
        prog="python -m co2.api has-users",
        description="Kiểm tra đã có người dùng đang hoạt động chưa",
    )
    ap.add_argument("--env-file", type=Path, action="append")
    a = ap.parse_args(argv)
    _load_env(a.env_file or [Path(".env"), Path("deploy/.env")])

    from co2.storage.config import ConfigError

    try:
        found = asyncio.run(_has_active_users())
    except ConfigError as exc:
        print(f"Lỗi cấu hình: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - mọi lỗi kết nối/truy vấn đều là "không xác định" (mã 2)
        print(f"Lỗi CSDL: {type(exc).__name__}", file=sys.stderr)
        return 2
    print("1" if found else "0")
    return 0 if found else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "create-user":
        return create_user_main(argv[1:])
    if argv and argv[0] == "has-users":
        return has_users_main(argv[1:])
    if argv and argv[0] == "reset-password":
        return reset_password_main(argv[1:])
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
