"""Đăng nhập và xác thực (U2a.6, U2a.7, U2a.10).

- `POST /auth/login` (công khai): tên + mật khẩu → access token JWT.
- `current_user`: dependency áp lên **toàn bộ router `/api/v1`** trừ `/auth/login` và `/health`
  (xem `app.create_app`). Mỗi request giải token rồi tra lại người dùng trong DB, nên khóa tài
  khoản có hiệu lực ngay; đổi lại mỗi request tốn một truy vấn nhỏ theo khóa chính.
- `GET /auth/me`, `POST /auth/change-password`.

Quy ước mã lỗi (giao diện tự về trang đăng nhập khi gặp **401**, nên 401 chỉ dùng cho "token thiếu/
sai/hết hạn" và "sai tên hoặc mật khẩu lúc đăng nhập"; mật khẩu hiện tại sai khi đổi mật khẩu là 400).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from anyio import to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from co2.api import security, users
from co2.api.db import get_session

SessionDep = Annotated[AsyncSession, Depends(get_session)]

_bearer = HTTPBearer(auto_error=False, description="Access token từ POST /auth/login")
_UNAUTHORIZED = {"WWW-Authenticate": "Bearer"}

login_router = APIRouter(prefix="/auth", tags=["auth"])
router = APIRouter(prefix="/auth", tags=["auth"])


@dataclass(frozen=True)
class CurrentUser:
    id: int
    username: str


# Dùng khi `API_AUTH_ENABLED=false` (dev local): mọi request coi như người dùng này
DEV_USER = CurrentUser(id=0, username="dev")


async def current_user(
    request: Request,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> CurrentUser:
    settings = request.app.state.settings
    if not settings.auth_enabled:
        return DEV_USER
    if credentials is None:
        raise HTTPException(401, "Chưa đăng nhập", headers=_UNAUTHORIZED)
    try:
        user_id = security.decode_access_token(credentials.credentials, settings.jwt_secret)
    except security.InvalidToken:
        raise HTTPException(
            401, "Token không hợp lệ hoặc đã hết hạn", headers=_UNAUTHORIZED
        ) from None
    user = await users.get_by_id(session, user_id)
    if user is None or not user.is_active:
        # Tài khoản bị xóa/khóa sau khi cấp token: coi như token không còn hiệu lực
        raise HTTPException(401, "Token không hợp lệ hoặc đã hết hạn", headers=_UNAUTHORIZED)
    return CurrentUser(id=user.id, username=user.username)


CurrentUserDep = Annotated[CurrentUser, Depends(current_user)]


# ---------------------------------------------------------------- schema
class LoginRequest(BaseModel):
    username: str = Field(max_length=256)
    # Trần chống băm chuỗi khổng lồ; độ dài tối thiểu không kiểm ở đăng nhập (chỉ khi đặt mật khẩu)
    password: str = Field(max_length=security.MAX_PASSWORD_LEN * 2)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # giây


class Me(BaseModel):
    id: int
    username: str


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=security.MAX_PASSWORD_LEN * 2)
    new_password: str


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------- endpoint
@login_router.post("/login", response_model=TokenResponse, summary="Đăng nhập, nhận access token")
async def login(body: LoginRequest, request: Request, session: SessionDep) -> TokenResponse:
    settings = request.app.state.settings
    limiter = request.app.state.login_limiter
    username = body.username.strip().lower()
    key = (username, client_ip(request))

    wait = limiter.retry_after(key)
    if wait:
        raise HTTPException(
            429, "Đăng nhập sai quá nhiều lần, thử lại sau", headers={"Retry-After": str(wait)}
        )

    user = await users.get_by_username(session, username)
    if user is None:
        # Vẫn băm một lần để thời gian phản hồi không tiết lộ tài khoản có tồn tại hay không
        await to_thread.run_sync(security.verify_dummy, body.password)
        ok = False
    else:
        ok = await to_thread.run_sync(security.verify_password, user.password_hash, body.password)
    if not ok or user is None:
        limiter.record_failure(key)
        # Cùng một thông báo cho "không có tên" và "sai mật khẩu"
        raise HTTPException(401, "Sai tên đăng nhập hoặc mật khẩu", headers=_UNAUTHORIZED)
    if not user.is_active:
        # Chỉ tiết lộ trạng thái khóa cho người đã nhập đúng mật khẩu
        raise HTTPException(403, "Tài khoản đã bị khóa")

    limiter.reset(key)
    if security.needs_rehash(user.password_hash):
        new_hash = await to_thread.run_sync(security.hash_password, body.password)
        await users.set_password(session, user.id, new_hash)
    await users.touch_login(session, user.id)
    token, expires_in = security.create_access_token(
        user.id, settings.jwt_secret, timedelta(minutes=settings.token_ttl_minutes)
    )
    return TokenResponse(access_token=token, expires_in=expires_in)


@router.get("/me", response_model=Me, summary="Người dùng hiện tại")
async def me(user: CurrentUserDep) -> Me:
    return Me(id=user.id, username=user.username)


@router.post("/change-password", status_code=204, summary="Đổi mật khẩu của chính mình")
async def change_password(
    body: ChangePasswordRequest, user: CurrentUserDep, session: SessionDep
) -> Response:
    if user.id == DEV_USER.id:
        raise HTTPException(400, "Không áp dụng khi đăng nhập đang tắt (API_AUTH_ENABLED=false)")
    record = await users.get_by_id(session, user.id)
    if record is None:
        raise HTTPException(401, "Token không hợp lệ hoặc đã hết hạn", headers=_UNAUTHORIZED)
    ok = await to_thread.run_sync(
        security.verify_password, record.password_hash, body.current_password
    )
    if not ok:
        raise HTTPException(400, "Mật khẩu hiện tại không đúng")
    if body.new_password == body.current_password:
        raise HTTPException(422, "Mật khẩu mới phải khác mật khẩu hiện tại")
    try:
        new_hash = await to_thread.run_sync(security.hash_password, body.new_password)
    except security.WeakPassword as exc:
        raise HTTPException(422, str(exc)) from None
    await users.set_password(session, user.id, new_hash)
    return Response(status_code=204)
