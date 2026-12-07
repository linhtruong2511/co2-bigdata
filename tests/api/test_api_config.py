"""U1.4: `ApiSettings` – giá trị mặc định + ghi đè từ môi trường."""

import pytest

from co2.api.config import ApiSettings
from co2.storage.config import ConfigError


def test_defaults_when_env_empty():
    s = ApiSettings.from_env({})
    assert s == ApiSettings()
    assert s.cors_origins == ()
    assert s.max_limit == 100_000
    assert s.auth_enabled is True  # mặc định an toàn: bật đăng nhập
    assert s.health_timeout_s == 3.0


def test_blank_values_are_treated_as_unset():
    s = ApiSettings.from_env(
        {"API_CORS_ORIGINS": "  ", "API_MAX_LIMIT": "", "API_AUTH_ENABLED": " "}
    )
    assert s == ApiSettings()


def test_overrides():
    s = ApiSettings.from_env(
        {
            "API_CORS_ORIGINS": "http://localhost:5173/, http://127.0.0.1:5173 ,",
            "API_MAX_LIMIT": "5000",
            "API_AUTH_ENABLED": "False",
            "API_HEALTH_TIMEOUT_S": "0.5",
        }
    )
    # bỏ khoảng trắng, dấu "/" cuối và phần tử rỗng
    assert s.cors_origins == ("http://localhost:5173", "http://127.0.0.1:5173")
    assert s.max_limit == 5000
    assert s.auth_enabled is False
    assert s.health_timeout_s == 0.5


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_auth_enabled_true_spellings(value):
    assert ApiSettings.from_env({"API_AUTH_ENABLED": value}).auth_enabled is True


@pytest.mark.parametrize("value", ["0", "false", "No", "OFF"])
def test_auth_enabled_false_spellings(value):
    assert ApiSettings.from_env({"API_AUTH_ENABLED": value}).auth_enabled is False


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("API_MAX_LIMIT", "abc"),
        ("API_MAX_LIMIT", "0"),
        ("API_MAX_LIMIT", "-5"),
        ("API_AUTH_ENABLED", "maybe"),
        ("API_HEALTH_TIMEOUT_S", "fast"),
        ("API_HEALTH_TIMEOUT_S", "0"),
        ("API_CORS_ORIGINS", "http://a.example,*"),
    ],
)
def test_invalid_values_raise(name, value):
    with pytest.raises(ConfigError, match=name):
        ApiSettings.from_env({name: value})


def test_auth_defaults():
    s = ApiSettings.from_env({})
    assert s.jwt_secret == ""  # không có mặc định; create_app từ chối khởi động
    assert s.token_ttl_minutes == 60
    assert (s.login_max_failures, s.login_window_minutes) == (5, 15)


def test_auth_overrides():
    s = ApiSettings.from_env(
        {
            "API_JWT_SECRET": " " + "k" * 40 + " ",
            "API_TOKEN_TTL_MINUTES": "480",
            "API_LOGIN_MAX_FAILURES": "3",
            "API_LOGIN_WINDOW_MINUTES": "30",
        }
    )
    assert s.jwt_secret == "k" * 40
    assert s.token_ttl_minutes == 480
    assert (s.login_max_failures, s.login_window_minutes) == (3, 30)


@pytest.mark.parametrize(
    "name", ["API_TOKEN_TTL_MINUTES", "API_LOGIN_MAX_FAILURES", "API_LOGIN_WINDOW_MINUTES"]
)
@pytest.mark.parametrize("value", ["0", "-1", "abc"])
def test_auth_numbers_validated(name, value):
    with pytest.raises(ConfigError, match=name):
        ApiSettings.from_env({name: value})


def test_airflow_defaults_mean_not_configured():
    s = ApiSettings.from_env({})
    assert s.airflow_url == ""  # chưa cấu hình: endpoint pipeline trả 503
    assert s.airflow_username == "admin"
    assert s.airflow_password == ""
    assert s.airflow_timeout_s == 10.0


def test_airflow_overrides_strip_trailing_slash_and_hide_password_in_repr():
    s = ApiSettings.from_env(
        {
            "API_AIRFLOW_URL": " http://airflow-apiserver:8080/ ",
            "API_AIRFLOW_USERNAME": "svc",
            "API_AIRFLOW_PASSWORD": "hunter2",
            "API_AIRFLOW_TIMEOUT_S": "2.5",
        }
    )
    assert s.airflow_url == "http://airflow-apiserver:8080"
    assert (s.airflow_username, s.airflow_password, s.airflow_timeout_s) == ("svc", "hunter2", 2.5)
    assert "hunter2" not in repr(s)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("API_AIRFLOW_URL", "airflow-apiserver:8080"),
        ("API_AIRFLOW_TIMEOUT_S", "soon"),
        ("API_AIRFLOW_TIMEOUT_S", "0"),
    ],
)
def test_airflow_invalid_values_raise(name, value):
    with pytest.raises(ConfigError, match=name):
        ApiSettings.from_env({name: value})


def test_dask_dashboard_url():
    assert ApiSettings.from_env({}).dask_dashboard_url == ""
    s = ApiSettings.from_env({"API_DASK_DASHBOARD_URL": "http://dask-scheduler:8787/"})
    assert s.dask_dashboard_url == "http://dask-scheduler:8787"
    with pytest.raises(ConfigError, match="API_DASK_DASHBOARD_URL"):
        ApiSettings.from_env({"API_DASK_DASHBOARD_URL": "dask-scheduler:8787"})
