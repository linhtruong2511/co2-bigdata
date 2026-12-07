"""U2a.4: băm mật khẩu và JWT (hàm thuần, không cần Docker)."""

import base64
import json
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from co2.api import security

SECRET = "s" * 64
OTHER_SECRET = "o" * 40
PASSWORD = "mat-khau-hop-le-1"


# ---------------------------------------------------------------- mật khẩu
def test_hash_is_argon2id_and_salted():
    h1, h2 = security.hash_password(PASSWORD), security.hash_password(PASSWORD)
    assert h1.startswith("$argon2id$")
    assert h1 != h2  # muối ngẫu nhiên
    assert PASSWORD not in h1


def test_verify_password():
    h = security.hash_password(PASSWORD)
    assert security.verify_password(h, PASSWORD) is True
    assert security.verify_password(h, PASSWORD + "x") is False
    assert security.verify_password(h, "") is False


@pytest.mark.parametrize("bad_hash", ["", "not-a-hash", "$argon2id$garbage"])
def test_verify_never_raises_on_broken_hash(bad_hash):
    assert security.verify_password(bad_hash, PASSWORD) is False


@pytest.mark.parametrize("password", ["", "ngan", "a" * (security.MIN_PASSWORD_LEN - 1)])
def test_short_password_rejected(password):
    with pytest.raises(security.WeakPassword):
        security.hash_password(password)


def test_too_long_password_rejected():
    with pytest.raises(security.WeakPassword):
        security.hash_password("a" * (security.MAX_PASSWORD_LEN + 1))
    security.hash_password("a" * security.MAX_PASSWORD_LEN)  # đúng trần thì được


def test_needs_rehash_false_for_fresh_hash():
    assert security.needs_rehash(security.hash_password(PASSWORD)) is False


def test_verify_dummy_does_not_raise():
    security.verify_dummy(PASSWORD)


# ---------------------------------------------------------------- JWT
def test_token_roundtrip():
    token, expires_in = security.create_access_token(42, SECRET, timedelta(minutes=30))
    assert expires_in == 1800
    assert security.decode_access_token(token, SECRET) == 42


def test_token_expired():
    past = datetime.now(UTC) - timedelta(hours=2)
    token, _ = security.create_access_token(1, SECRET, timedelta(minutes=5), now=past)
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(token, SECRET)


def test_token_wrong_secret():
    token, _ = security.create_access_token(1, SECRET, timedelta(minutes=5))
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(token, OTHER_SECRET)


def test_token_tampered_payload():
    token, _ = security.create_access_token(1, SECRET, timedelta(minutes=5))
    head, payload, sig = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims["sub"] = "2"
    forged = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(f"{head}.{forged}.{sig}", SECRET)


def test_alg_none_rejected():
    claims = {"sub": "1", "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp())}
    unsigned = jwt.encode(claims, key=None, algorithm="none")
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(unsigned, SECRET)


def test_other_hmac_algorithm_rejected():
    # Cùng khóa nhưng HS512: chỉ HS256 được chấp nhận
    claims = {"sub": "1", "exp": datetime.now(UTC) + timedelta(hours=1)}
    token = jwt.encode(claims, SECRET, algorithm="HS512")
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(token, SECRET)


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "1"},  # thiếu exp
        {"exp": datetime.now(UTC) + timedelta(hours=1)},  # thiếu sub
        {"sub": "abc", "exp": datetime.now(UTC) + timedelta(hours=1)},  # sub không phải số
    ],
)
def test_token_missing_or_malformed_claims(claims):
    token = jwt.encode(claims, SECRET, algorithm="HS256")
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(token, SECRET)


@pytest.mark.parametrize("junk", ["", "abc", "a.b.c", "Bearer xyz"])
def test_garbage_token(junk):
    with pytest.raises(security.InvalidToken):
        security.decode_access_token(junk, SECRET)
