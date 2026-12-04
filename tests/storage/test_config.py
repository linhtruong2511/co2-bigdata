import pytest

from co2.storage.config import ConfigError, Settings

BASE = {
    "POSTGRES_USER": "u",
    "POSTGRES_PASSWORD": "p@ss:w/rd",
    "S3_ACCESS_KEY": "ak",
    "S3_SECRET_KEY": "sk",
}


def test_defaults():
    s = Settings.from_env(BASE)
    assert (s.postgres.host, s.postgres.port, s.postgres.database) == ("127.0.0.1", 5432, "co2")
    assert s.s3.endpoint_url == "http://127.0.0.1:8333"
    assert s.s3.region == "us-east-1"


def test_overrides():
    s = Settings.from_env(
        BASE | {"POSTGRES_PORT": "6543", "S3_PORT": "9000", "POSTGRES_HOST": "db"}
    )
    assert s.postgres.port == 6543 and s.postgres.host == "db"
    assert s.s3.endpoint_url == "http://127.0.0.1:9000"


def test_explicit_endpoint_wins_over_port():
    s = Settings.from_env(BASE | {"S3_PORT": "9000", "S3_ENDPOINT_URL": "http://s3:8333"})
    assert s.s3.endpoint_url == "http://s3:8333"


@pytest.mark.parametrize("missing", list(BASE))
def test_missing_required(missing):
    env = {k: v for k, v in BASE.items() if k != missing}
    with pytest.raises(ConfigError, match=missing):
        Settings.from_env(env)


def test_bad_port():
    with pytest.raises(ConfigError, match="POSTGRES_PORT"):
        Settings.from_env(BASE | {"POSTGRES_PORT": "abc"})


def test_secrets_not_in_repr():
    assert "p@ss" not in repr(Settings.from_env(BASE))
    assert "sk" not in repr(Settings.from_env(BASE).s3)
