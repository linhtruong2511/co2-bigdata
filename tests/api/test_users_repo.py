"""U2a.3: truy cập bảng `users` (cần Postgres; dùng schema tạm, xem fixture `auth_engine`)."""

import asyncio

import pytest

from co2.api import users
from co2.api.db import make_sessionmaker

pytestmark = [pytest.mark.anyio, pytest.mark.integration]


@pytest.fixture
async def session(auth_engine):
    async with make_sessionmaker(auth_engine)() as s:
        yield s


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Alice", "alice"), ("  bob.smith  ", "bob.smith"), ("a-b_c@d.e", "a-b_c@d.e")],
)
def test_normalize_username(raw, expected):
    assert users.normalize_username(raw) == expected


@pytest.mark.parametrize("raw", ["", "ab", "a b", "-abc", "a" * 65, "tên-có-dấu", "x/y", "a\nb"])
def test_normalize_username_rejects(raw):
    with pytest.raises(users.InvalidUsername):
        users.normalize_username(raw)


async def test_create_and_get(session):
    u = await users.create(session, "Alice", "hash-1")
    assert u.id and u.username == "alice" and u.is_active is True
    assert u.created_at is not None and u.last_login_at is None
    assert (await users.get_by_username(session, "ALICE")).id == u.id
    assert (await users.get_by_id(session, u.id)).username == "alice"
    assert await users.get_by_username(session, "ghost") is None
    assert await users.get_by_id(session, 999_999) is None


async def test_username_unique_case_insensitive(session):
    await users.create(session, "alice", "h")
    with pytest.raises(users.UserExists):
        await users.create(session, "ALICE", "h")
    # phiên vẫn dùng được sau lỗi
    assert (await users.create(session, "bob", "h")).username == "bob"


async def test_database_rejects_uppercase_username(session, auth_engine):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    async with auth_engine.connect() as conn:
        with pytest.raises(IntegrityError, match="ck_users_username_lower"):
            await conn.execute(
                text("INSERT INTO users (username, password_hash) VALUES ('Upper', 'h')")
            )


async def test_list_is_ordered_by_id(session):
    for name in ("carol", "alice", "bob"):
        await users.create(session, name, "h")
    assert [u.username for u in await users.list_users(session)] == ["carol", "alice", "bob"]


async def test_set_password(session):
    u = await users.create(session, "alice", "old")
    assert await users.set_password(session, u.id, "new") is True
    await session.refresh(u)
    assert u.password_hash == "new"
    assert await users.set_password(session, 999_999, "x") is False


async def test_touch_login_sets_timestamp(session):
    u = await users.create(session, "alice", "h")
    await users.touch_login(session, u.id)
    await session.refresh(u)
    assert u.last_login_at is not None


async def test_set_active_lock_and_unlock(session):
    a = await users.create(session, "alice", "h")
    b = await users.create(session, "bob", "h")
    assert (await users.set_active(session, b.id, False)).is_active is False
    assert (await users.set_active(session, b.id, True)).is_active is True
    assert await users.set_active(session, 999_999, False) is None
    await session.refresh(a)  # rollback làm hết hạn thuộc tính đã nạp
    assert a.is_active


async def test_cannot_lock_the_last_active_user(session):
    a = await users.create(session, "alice", "h")
    b = await users.create(session, "bob", "h")
    a_id, b_id = a.id, b.id  # rollback làm hết hạn thuộc tính đã nạp
    await users.set_active(session, b_id, False)
    with pytest.raises(users.LastActiveUser):
        await users.set_active(session, a_id, False)
    await session.refresh(a)
    assert a.is_active  # không bị đổi
    # Khóa lại người đã khóa thì không sao (không còn "hoạt động" nào bị mất)
    assert (await users.set_active(session, b_id, False)).is_active is False


async def test_concurrent_locks_leave_one_active(auth_engine):
    """Hai request cùng khóa hai người dùng hoạt động cuối cùng: đúng một cái thành công."""
    maker = make_sessionmaker(auth_engine)
    async with maker() as s:
        a = await users.create(s, "alice", "h")
        b = await users.create(s, "bob", "h")

    async def lock(user_id):
        async with maker() as s:
            try:
                await users.set_active(s, user_id, False)
                return "ok"
            except users.LastActiveUser:
                return "refused"

    results = await asyncio.gather(lock(a.id), lock(b.id))
    assert sorted(results) == ["ok", "refused"]
    async with maker() as s:
        assert sum(u.is_active for u in await users.list_users(s)) == 1
