"""U2a.6–U2a.10: đăng nhập, bảo vệ route, quản lý người dùng, đổi mật khẩu (cần Postgres; dùng schema
tạm, xem fixture `auth_engine`)."""

from dataclasses import replace

import pytest
from tests.api.conftest import TEST_JWT_SECRET, bearer, login

from co2.api.config import ApiSettings

pytestmark = [pytest.mark.anyio, pytest.mark.integration]

PW = "mat-khau-hop-le-1"


# ---------------------------------------------------------------- đăng nhập
async def test_login_then_me(auth_client, add_user):
    await add_user("alice")
    r = await login(auth_client, "alice")
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 60 * 60
    me = await auth_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["username"] == "alice"


async def test_login_is_case_insensitive_and_trims(auth_client, add_user):
    await add_user("alice")
    assert (await login(auth_client, "  ALICE ")).status_code == 200


async def test_login_records_last_login(auth_client, add_user):
    await add_user("alice")
    h = await add_user("boss")
    headers = await bearer(auth_client, "boss")
    users = (await auth_client.get("/api/v1/users", headers=headers)).json()
    by_name = {u["username"]: u for u in users}
    assert by_name["alice"]["last_login_at"] is None
    assert by_name["boss"]["last_login_at"] is not None
    assert h.id


async def test_wrong_password_and_unknown_user_look_identical(auth_client, add_user):
    await add_user("alice")
    wrong = await login(auth_client, "alice", "sai-mat-khau-nhe")
    unknown = await login(auth_client, "nobody", "sai-mat-khau-nhe")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.headers["www-authenticate"] == "Bearer"


async def test_locked_account_is_403_only_with_the_right_password(auth_client, add_user):
    await add_user("boss")
    victim = await add_user("alice")
    headers = await bearer(auth_client, "boss")
    r = await auth_client.patch(
        f"/api/v1/users/{victim.id}", json={"is_active": False}, headers=headers
    )
    assert r.status_code == 200
    assert (await login(auth_client, "alice")).status_code == 403
    # Sai mật khẩu thì không lộ trạng thái khóa
    assert (await login(auth_client, "alice", "sai-mat-khau-nhe")).status_code == 401


async def test_token_of_a_locked_account_stops_working_immediately(auth_client, add_user):
    await add_user("boss")
    victim = await add_user("alice")
    alice_headers = await bearer(auth_client, "alice")
    assert (await auth_client.get("/api/v1/auth/me", headers=alice_headers)).status_code == 200
    boss = await bearer(auth_client, "boss")
    await auth_client.patch(f"/api/v1/users/{victim.id}", json={"is_active": False}, headers=boss)
    assert (await auth_client.get("/api/v1/auth/me", headers=alice_headers)).status_code == 401


async def test_rate_limit_blocks_even_the_right_password_then_success_resets(
    make_client, auth_engine, add_user_for
):
    settings = ApiSettings(jwt_secret=TEST_JWT_SECRET, login_max_failures=3)
    async with make_client(settings, engine=auth_engine, authenticated=False) as c:
        await add_user_for(c, "alice")
        for _ in range(3):
            assert (await login(c, "alice", "sai-mat-khau-nhe")).status_code == 401
        blocked = await login(c, "alice")  # đúng mật khẩu nhưng đang bị chặn
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) > 0
        # Khóa theo (tên, IP): tên khác vẫn đăng nhập được
        await add_user_for(c, "bob")
        assert (await login(c, "bob")).status_code == 200
        # Hết cửa sổ thì thử lại được, và đăng nhập đúng xóa bộ đếm
        limiter = c.app.state.login_limiter
        limiter._failures.clear()
        assert (await login(c, "alice")).status_code == 200
        for _ in range(2):
            assert (await login(c, "alice", "sai-mat-khau-nhe")).status_code == 401
        assert (await login(c, "alice")).status_code == 200
        assert limiter.retry_after(("alice", "127.0.0.1")) == 0


async def test_rate_limit_counts_unknown_users_too(make_client, auth_engine):
    settings = ApiSettings(jwt_secret=TEST_JWT_SECRET, login_max_failures=2)
    async with make_client(settings, engine=auth_engine, authenticated=False) as c:
        for _ in range(2):
            assert (await login(c, "ghost")).status_code == 401
        assert (await login(c, "ghost")).status_code == 429  # không phân biệt có/không tài khoản


# ---------------------------------------------------------------- quản lý người dùng
async def test_create_and_list_users(auth_client, add_user):
    await add_user("boss")
    headers = await bearer(auth_client, "boss")
    r = await auth_client.post(
        "/api/v1/users", json={"username": "  Carol ", "password": PW}, headers=headers
    )
    assert r.status_code == 201
    body = r.json()
    assert body["username"] == "carol"
    assert body["is_active"] is True
    assert "password" not in body and "password_hash" not in body
    assert (await login(auth_client, "carol")).status_code == 200
    listing = (await auth_client.get("/api/v1/users", headers=headers)).json()
    assert [u["username"] for u in listing] == ["boss", "carol"]
    assert all("password_hash" not in u for u in listing)


async def test_create_user_errors(auth_client, add_user):
    await add_user("boss")
    h = await bearer(auth_client, "boss")
    post = lambda body: auth_client.post("/api/v1/users", json=body, headers=h)
    assert (await post({"username": "BOSS", "password": PW})).status_code == 409
    assert (await post({"username": "x y", "password": PW})).status_code == 422
    assert (await post({"username": "dave", "password": "ngan"})).status_code == 422
    assert (await post({"username": "dave"})).status_code == 422
    assert [u["username"] for u in (await auth_client.get("/api/v1/users", headers=h)).json()] == [
        "boss"
    ]


async def test_reset_password(auth_client, add_user):
    await add_user("boss")
    target = await add_user("alice")
    h = await bearer(auth_client, "boss")
    r = await auth_client.patch(
        f"/api/v1/users/{target.id}", json={"password": "mat-khau-moi-123"}, headers=h
    )
    assert r.status_code == 200
    assert (await login(auth_client, "alice")).status_code == 401
    assert (await login(auth_client, "alice", "mat-khau-moi-123")).status_code == 200


async def test_patch_validation(auth_client, add_user):
    boss = await add_user("boss")
    target = await add_user("alice")
    h = await bearer(auth_client, "boss")
    patch = lambda uid, body: auth_client.patch(f"/api/v1/users/{uid}", json=body, headers=h)
    assert (await patch(target.id, {})).status_code == 422
    assert (await patch(target.id, {"password": "ngan"})).status_code == 422
    assert (await login(auth_client, "alice")).status_code == 200  # mật khẩu cũ còn nguyên
    assert (await patch(999_999, {"is_active": False})).status_code == 404
    # Không khóa chính mình
    assert (await patch(boss.id, {"is_active": False})).status_code == 400
    assert (await auth_client.get("/api/v1/auth/me", headers=h)).status_code == 200


async def test_lock_last_active_user_is_refused_and_leaves_password_untouched(
    make_client, auth_engine, add_user_for
):
    """Chỉ đạt được khi người gọi không phải người bị khóa: dùng chế độ dev (id 0)."""
    settings = ApiSettings(auth_enabled=False)
    async with make_client(settings, engine=auth_engine, authenticated=False) as c:
        only = await add_user_for(c, "alice")
        r = await c.patch(
            f"/api/v1/users/{only.id}", json={"is_active": False, "password": "mat-khau-moi-123"}
        )
        assert r.status_code == 409
        # Đổi trạng thái bị từ chối thì mật khẩu cũng chưa đổi
        assert (await login(c, "alice")).status_code == 200
        assert (await login(c, "alice", "mat-khau-moi-123")).status_code == 401


# ---------------------------------------------------------------- đổi mật khẩu
async def test_change_password(auth_client, add_user):
    await add_user("alice")
    h = await bearer(auth_client, "alice")
    r = await auth_client.post(
        "/api/v1/auth/change-password",
        json={"current_password": PW, "new_password": "mat-khau-moi-123"},
        headers=h,
    )
    assert r.status_code == 204
    assert (await login(auth_client, "alice")).status_code == 401
    assert (await login(auth_client, "alice", "mat-khau-moi-123")).status_code == 200


@pytest.mark.parametrize(
    ("current", "new", "status"),
    [
        ("sai-mat-khau-nhe", "mat-khau-moi-123", 400),  # KHÔNG phải 401: FE sẽ tự đăng xuất
        (PW, PW, 422),
        (PW, "ngan", 422),
    ],
)
async def test_change_password_errors(auth_client, add_user, current, new, status):
    await add_user("alice")
    h = await bearer(auth_client, "alice")
    r = await auth_client.post(
        "/api/v1/auth/change-password",
        json={"current_password": current, "new_password": new},
        headers=h,
    )
    assert r.status_code == status
    assert (await login(auth_client, "alice")).status_code == 200  # mật khẩu không đổi


async def test_change_password_requires_login(auth_client):
    r = await auth_client.post(
        "/api/v1/auth/change-password", json={"current_password": PW, "new_password": PW + "x"}
    )
    assert r.status_code == 401


async def test_ttl_comes_from_settings(make_client, auth_engine, add_user_for):
    settings = replace(ApiSettings(jwt_secret=TEST_JWT_SECRET), token_ttl_minutes=5)
    async with make_client(settings, engine=auth_engine, authenticated=False) as c:
        await add_user_for(c, "alice")
        assert (await login(c, "alice")).json()["expires_in"] == 300
