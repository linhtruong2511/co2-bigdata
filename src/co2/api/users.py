"""Truy cập bảng `users` (U2a.3). Hàm `async`, nhận `AsyncSession` và tự `commit` khi ghi (một
phiên mỗi request, xem `db.get_session`). Chỉ làm việc với băm mật khẩu; băm/kiểm nằm ở `security`.
"""

from __future__ import annotations

import re

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from co2.storage.models import User

_USERNAME_RE = re.compile(r"[a-z0-9][a-z0-9._@-]{2,63}")


class InvalidUsername(ValueError):
    pass


class UserExists(Exception):
    """Tên đăng nhập đã có (không phân biệt hoa thường)."""


class LastActiveUser(Exception):
    """Không được khóa người dùng hoạt động cuối cùng (sẽ không còn ai đăng nhập được)."""


def normalize_username(raw: str) -> str:
    """Bỏ khoảng trắng hai đầu, chuyển chữ thường, kiểm ký tự (3–64, `a-z 0-9 . _ @ -`)."""
    name = raw.strip().lower()
    if not _USERNAME_RE.fullmatch(name):
        raise InvalidUsername(
            "Tên đăng nhập dài 3–64 ký tự, gồm chữ, số và . _ @ - (bắt đầu bằng chữ hoặc số)"
        )
    return name


async def get_by_id(session: AsyncSession, user_id: int) -> User | None:
    return await session.get(User, user_id)


async def get_by_username(session: AsyncSession, username: str) -> User | None:
    """Tra theo tên (đã chuẩn hóa chữ thường); tên sai định dạng cũng chỉ là "không có"."""
    return (
        await session.execute(select(User).where(User.username == username.strip().lower()))
    ).scalar_one_or_none()


async def list_users(session: AsyncSession) -> list[User]:
    return list((await session.execute(select(User).order_by(User.id))).scalars())


async def has_active(session: AsyncSession) -> bool:
    """Có ít nhất một tài khoản đang hoạt động (`is_active`) hay chưa."""
    found = await session.execute(select(User.id).where(User.is_active).limit(1))
    return found.first() is not None


async def create(session: AsyncSession, username: str, password_hash: str) -> User:
    user = User(username=normalize_username(username), password_hash=password_hash)
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise UserExists(user.username) from None
    return user


async def set_password(session: AsyncSession, user_id: int, password_hash: str) -> bool:
    """False nếu không có người dùng."""
    res = await session.execute(
        update(User).where(User.id == user_id).values(password_hash=password_hash)
    )
    await session.commit()
    return res.rowcount > 0


async def set_active(session: AsyncSession, user_id: int, active: bool) -> User | None:
    """Khóa/mở tài khoản; trả người dùng sau khi đổi, None nếu không có.

    Khóa người dùng hoạt động cuối cùng → `LastActiveUser`. Mọi dòng liên quan (người dùng đích và
    những người đang hoạt động) bị khóa `FOR UPDATE` trong **một câu lệnh theo thứ tự id**, để hai
    request khóa hai người cuối cùng cùng lúc không cùng qua kiểm tra và cũng không bị deadlock.
    """
    rows = (
        (
            await session.execute(
                select(User)
                .where(or_(User.is_active, User.id == user_id))
                .order_by(User.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    user = next((u for u in rows if u.id == user_id), None)
    if user is None:
        await session.rollback()
        return None
    if not active and user.is_active and not any(u.is_active and u.id != user_id for u in rows):
        await session.rollback()
        raise LastActiveUser
    user.is_active = active
    await session.commit()
    return user


async def touch_login(session: AsyncSession, user_id: int) -> None:
    await session.execute(update(User).where(User.id == user_id).values(last_login_at=func.now()))
    await session.commit()
