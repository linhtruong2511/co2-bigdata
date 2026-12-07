"""Băm/kiểm mật khẩu (argon2id) và access token JWT (HS256) – hàm thuần, không đụng DB (U2a.4).

- Mật khẩu: `argon2-cffi` với tham số mặc định của thư viện (argon2id). Băm tốn CPU (~vài chục ms)
  nên hàm gọi từ endpoint `async` phải chạy trong threadpool (`anyio.to_thread`), xem `auth.py`.
- Token: chỉ chấp nhận HS256 (danh sách thuật toán cố định, nên token ký `none` hoặc thuật toán
  khác bị từ chối) và bắt buộc có `exp` và `sub`. Không có refresh token và không có danh sách thu
  hồi: token hợp lệ đến khi hết hạn, nhưng mỗi request vẫn tra lại người dùng trong DB nên khóa tài
  khoản có hiệu lực ngay (xem `auth.current_user`).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

ALGORITHM = "HS256"
MIN_PASSWORD_LEN = 10
# Chặn băm chuỗi quá dài (argon2 chạy trên toàn bộ đầu vào): 128 ký tự là đủ cho mật khẩu thật
MAX_PASSWORD_LEN = 128

_hasher = PasswordHasher()
# Băm giả để tốn thời gian như một phép kiểm tra thật khi tên đăng nhập không tồn tại
_DUMMY_HASH: str | None = None


class InvalidToken(Exception):
    """Token sai chữ ký, hết hạn, thiếu trường bắt buộc hoặc sai thuật toán."""


class WeakPassword(ValueError):
    """Mật khẩu không đạt yêu cầu độ dài."""


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LEN:
        raise WeakPassword(f"Mật khẩu phải dài ít nhất {MIN_PASSWORD_LEN} ký tự")
    if len(password) > MAX_PASSWORD_LEN:
        raise WeakPassword(f"Mật khẩu không được dài quá {MAX_PASSWORD_LEN} ký tự")


def hash_password(password: str) -> str:
    validate_password(password)
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Đúng/sai; không bao giờ ném lỗi (băm hỏng trong DB cũng coi là sai)."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Băm cũ theo tham số yếu hơn mặc định hiện tại (nên băm lại khi đăng nhập thành công)."""
    return _hasher.check_needs_rehash(password_hash)


def verify_dummy(password: str) -> None:
    """Tốn cùng thời gian một phép `verify_password` khi tên đăng nhập không tồn tại, để thời
    gian phản hồi không tiết lộ tài khoản nào có thật."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = _hasher.hash("dummy-password-for-timing")
    verify_password(_DUMMY_HASH, password)


def create_access_token(
    user_id: int, secret: str, ttl: timedelta, *, now: datetime | None = None
) -> tuple[str, int]:
    """Trả `(token, expires_in_giây)`. `sub` là id người dùng dạng chuỗi (chuẩn RFC 7519)."""
    now = now or datetime.now(UTC)
    payload = {"sub": str(user_id), "iat": now, "exp": now + ttl}
    return jwt.encode(payload, secret, algorithm=ALGORITHM), int(ttl.total_seconds())


def decode_access_token(token: str, secret: str) -> int:
    """Trả id người dùng; mọi lỗi (hết hạn, sai chữ ký, thuật toán lạ, thiếu `sub`/`exp`, `sub`
    không phải số) đều thành `InvalidToken`."""
    try:
        payload = jwt.decode(
            token, secret, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]}
        )
        return int(payload["sub"])
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise InvalidToken(type(exc).__name__) from exc
