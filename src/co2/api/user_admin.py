"""Quản lý người dùng (U2a.9): `GET/POST /users`, `PATCH /users/{id}`.

Vì ai đăng nhập được cũng toàn quyền, ràng buộc duy nhất: không khóa chính mình và không khóa
người dùng hoạt động cuối cùng (xem `users.set_active`). Phản hồi không bao giờ chứa băm mật khẩu.
"""

from __future__ import annotations

from datetime import datetime

from anyio import to_thread
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from co2.api import security, users
from co2.api.auth import CurrentUserDep, SessionDep

router = APIRouter(prefix="/users", tags=["users"])


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class UserCreate(BaseModel):
    username: str
    password: str


class UserPatch(BaseModel):
    is_active: bool | None = None
    password: str | None = None


async def _hash(password: str) -> str:
    try:
        return await to_thread.run_sync(security.hash_password, password)
    except security.WeakPassword as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("", response_model=list[UserOut], summary="Danh sách người dùng")
async def list_users(_: CurrentUserDep, session: SessionDep) -> list[UserOut]:
    return [UserOut.model_validate(u) for u in await users.list_users(session)]


@router.post("", response_model=UserOut, status_code=201, summary="Tạo người dùng")
async def create_user(body: UserCreate, _: CurrentUserDep, session: SessionDep) -> UserOut:
    try:
        username = users.normalize_username(body.username)
    except users.InvalidUsername as exc:
        raise HTTPException(422, str(exc)) from None
    password_hash = await _hash(body.password)
    try:
        user = await users.create(session, username, password_hash)
    except users.UserExists:
        raise HTTPException(409, "Tên đăng nhập đã tồn tại") from None
    return UserOut.model_validate(user)


@router.patch("/{user_id}", response_model=UserOut, summary="Khóa/mở tài khoản, đặt lại mật khẩu")
async def patch_user(
    user_id: int, body: UserPatch, me: CurrentUserDep, session: SessionDep
) -> UserOut:
    if body.is_active is None and body.password is None:
        raise HTTPException(422, "Cần ít nhất một trường: is_active hoặc password")
    if body.is_active is False and user_id == me.id:
        raise HTTPException(400, "Không thể khóa chính mình")
    if await users.get_by_id(session, user_id) is None:
        raise HTTPException(404, "Không có người dùng này")
    # Đổi trạng thái trước: nếu bị từ chối (người dùng cuối cùng) thì chưa đổi mật khẩu
    if body.is_active is not None:
        try:
            await users.set_active(session, user_id, body.is_active)
        except users.LastActiveUser:
            raise HTTPException(409, "Không thể khóa người dùng hoạt động cuối cùng") from None
    if body.password is not None:
        await users.set_password(session, user_id, await _hash(body.password))
    user = await users.get_by_id(session, user_id)
    if user is None:  # bị xóa giữa chừng (hiện chưa có API xóa)
        raise HTTPException(404, "Không có người dùng này")
    await session.refresh(user)
    return UserOut.model_validate(user)
