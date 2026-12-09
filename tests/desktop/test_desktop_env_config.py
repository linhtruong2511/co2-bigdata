"""desktop.core.env_config: sinh khóa, giữ secret cũ, cài đặt người dùng, Earthdata, quoting `.env`."""

from __future__ import annotations

import base64
import re

import pytest

from desktop.core import env_config as ec

SECRETS = ec.SECRET_KEYS


def _plan(repo, settings=None, **kw):
    return ec.plan_deploy_env(repo, settings, **kw)


def _write_env(repo, text):
    (repo / ".env").write_bytes(
        text.encode("utf-8")
    )  # write_text sẽ đổi LF thành CRLF trên Windows


def _real_env_text(repo, **overrides):
    """`.env` có đủ secret thật (đủ dài, Fernet hợp lệ) cùng các cổng bắt buộc."""
    values = {
        "POSTGRES_USER": "co2",
        "POSTGRES_PASSWORD": "pg-mat-khau-that",
        "POSTGRES_PORT": "5555",
        "S3_ACCESS_KEY": "akey123",
        "S3_SECRET_KEY": "skey456",
        "S3_PORT": "8334",
        "SEAWEEDFS_PORT": "9334",
        "SEAWEEDFS_FILER_PORT": "8889",
        "SEAWEEDFS_TAG": "3.80",
        "AIRFLOW_FERNET_KEY": ec.generate_secret("AIRFLOW_FERNET_KEY"),
        "AIRFLOW_JWT_SECRET": "a" * 64,
        "API_JWT_SECRET": "b" * 64,
    }
    values.update(overrides)
    lines = "\n".join(f"{k}={v}" for k, v in values.items())
    return f"# chú thích của người dùng\n{lines}\nCUSTOM_FLAG=1\n"


# ---------------------------------------------------------------- parse / format
def test_parse_env_handles_comments_quotes_export_and_duplicates():
    text = (
        "# bình luận\n"
        "A=1\n"
        "  export B = hai \n"
        "C='x # y'\n"
        'D="a\\"b"\n'
        "E=giá trị # chú thích cuối dòng\n"
        "F=\n"
        "G=a#b\n"
        "A=3\n"
        "không hợp lệ\n"
    )
    assert ec.parse_env(text) == {
        "A": "3",
        "B": "hai",
        "C": "x # y",
        "D": 'a"b',
        "E": "giá trị",
        "F": "",
        "G": "a#b",
    }


@pytest.mark.parametrize(
    "value",
    [
        "abc",
        "D:/backups/co2",
        "có dấu cách",
        "a#b c",
        "pa$$word",
        "it's",
        'say "hi"',
        "back\\slash",
        'it\'s "quoted" \\ end',
        "",
    ],
)
def test_format_env_value_round_trips(value):
    assert ec.parse_env(f"K={ec.format_env_value(value)}") == {"K": value}


def test_format_env_value_rejects_newlines_and_ambiguous_quotes():
    with pytest.raises(ec.EnvConfigError):
        ec.format_env_value("a\nb")
    with pytest.raises(ec.EnvConfigError):
        ec.format_env_value("it's $HOME")


def test_apply_values_replaces_uncomments_and_appends_keeping_the_rest():
    text = "# đầu\nA=1\n# B=2\nC=3\n"
    out = ec.apply_values(text, {"A": "x", "B": "y", "Z": "z"})
    assert out.splitlines() == [
        "# đầu",
        "A=x",
        "B=y",
        "C=3",
        "",
        "# Thêm bởi ứng dụng Desktop",
        "Z=z",
    ]


def test_apply_values_does_not_touch_other_keys_that_share_a_prefix():
    out = ec.apply_values("API_PORT=1\n# API_PORT_X=2\n", {"API_PORT": "9"})
    assert out.splitlines() == ["API_PORT=9", "# API_PORT_X=2"]


# ---------------------------------------------------------------- sinh khóa
def test_generated_secrets_have_the_documented_formats():
    assert re.fullmatch(r"[0-9a-f]{64}", ec.generate_secret("API_JWT_SECRET"))
    assert re.fullmatch(r"[0-9a-f]{64}", ec.generate_secret("AIRFLOW_JWT_SECRET"))
    assert len(base64.urlsafe_b64decode(ec.generate_secret("AIRFLOW_FERNET_KEY"))) == 32
    assert re.fullmatch(r"[A-Za-z0-9_-]{32}", ec.generate_secret("POSTGRES_PASSWORD"))
    assert re.fullmatch(r"[0-9a-f]{20}", ec.generate_secret("S3_ACCESS_KEY"))
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", ec.generate_secret("S3_SECRET_KEY"))
    assert ec.generate_secret("API_JWT_SECRET") != ec.generate_secret("API_JWT_SECRET")
    with pytest.raises(KeyError):
        ec.generate_secret("KHONG_CO")


def test_fresh_plan_generates_every_secret_and_required_settings(repo):
    plan = _plan(repo)
    assert not plan.existed and plan.changed
    assert plan.generated == SECRETS and plan.kept == ()
    parsed = ec.parse_env(plan.text)
    assert parsed == plan.values or all(parsed[k] == v for k, v in plan.values.items())
    assert not any(ec.is_placeholder(parsed[k]) for k in SECRETS)
    assert "doi_" not in plan.text
    # Compose không có mặc định cho các biến này
    assert parsed["POSTGRES_USER"] == "co2"
    assert parsed["POSTGRES_PORT"] == "5433"
    for key in ("S3_PORT", "SEAWEEDFS_PORT", "SEAWEEDFS_FILER_PORT"):
        assert parsed[key].isdigit()
    assert parsed["SEAWEEDFS_TAG"] == "latest"
    # tất cả khóa đều khác nhau (không dùng lại khóa Airflow cho API)
    assert len({parsed[k] for k in SECRETS}) == len(SECRETS)
    # chú thích của .env.example vẫn còn
    assert "KHÔNG commit .env" in plan.text


def test_plan_does_not_write_until_asked(repo):
    plan = _plan(repo)
    assert not (repo / ".env").exists()
    path = ec.write_env_plan(plan)
    assert path.read_text(encoding="utf-8") == plan.text


def test_existing_real_secrets_are_kept_verbatim(repo):
    text = _real_env_text(repo)
    _write_env(repo, text)
    plan = _plan(repo)
    assert plan.kept == SECRETS and plan.generated == ()
    assert not plan.changed and plan.text == text
    assert plan.warnings == ()
    ec.write_env_plan(plan)
    assert (repo / ".env").read_text(encoding="utf-8") == text
    assert not (repo / ".env.bak").exists()


def test_placeholder_secrets_are_replaced_but_real_ones_stay(repo):
    text = _real_env_text(
        repo, POSTGRES_PASSWORD="doi_mat_khau_nay", S3_SECRET_KEY="doi_secret_key_nay"
    )
    _write_env(repo, text)
    old = ec.parse_env(text)
    plan = _plan(repo)
    assert set(plan.generated) == {"POSTGRES_PASSWORD", "S3_SECRET_KEY"}
    new = ec.parse_env(plan.text)
    assert new["POSTGRES_PASSWORD"] != "doi_mat_khau_nay"
    for key in set(SECRETS) - set(plan.generated):
        assert new[key] == old[key]
    assert "CUSTOM_FLAG=1" in plan.text and "# chú thích của người dùng" in plan.text


def test_regenerate_flag_replaces_everything_with_a_warning(repo):
    text = _real_env_text(repo)
    _write_env(repo, text)
    old = ec.parse_env(text)
    plan = _plan(repo, regenerate_secrets=True)
    new = ec.parse_env(plan.text)
    assert plan.generated == SECRETS and plan.kept == ()
    assert all(new[k] != old[k] for k in SECRETS)
    assert any("sinh lại" in w for w in plan.warnings)


def test_unusable_existing_secrets_are_regenerated_with_a_warning(repo):
    text = _real_env_text(repo, API_JWT_SECRET="ngan", AIRFLOW_FERNET_KEY="khong-phai-fernet")
    _write_env(repo, text)
    plan = _plan(repo)
    assert set(plan.generated) == {"API_JWT_SECRET", "AIRFLOW_FERNET_KEY"}
    assert len(plan.warnings) == 2
    assert all("sinh lại" in w for w in plan.warnings)


def test_secrets_never_appear_in_repr_or_masked_values(repo):
    plan = _plan(repo)
    shown = repr(plan) + repr(plan.masked_values())
    for key in SECRETS:
        assert plan.values[key] not in shown
    assert plan.masked_values()["API_JWT_SECRET"] == "********"
    assert plan.masked_values()["POSTGRES_USER"] == "co2"


def test_secret_values_are_not_leaked_through_error_messages(repo):
    _write_env(repo, _real_env_text(repo))
    with pytest.raises(ec.EnvConfigError) as exc:
        _plan(repo, {"API_PORT": "x"})
    for value in ec.parse_env((repo / ".env").read_text(encoding="utf-8")).values():
        if len(value) > 8:
            assert value not in str(exc.value)


# ---------------------------------------------------------------- cài đặt người dùng
def test_user_settings_update_existing_values_and_report_them(repo):
    _write_env(repo, _real_env_text(repo))
    plan = _plan(
        repo,
        {
            "API_PORT": "8010",
            "WEB_PORT": 8090,
            "BACKUP_HOST_DIR": "D:\\Sao Luu\\co2",
            "DASK_WORKER_MEMORY": "6GiB",
            "POSTGRES_PORT": "5555",  # không đổi -> không tính là cập nhật
        },
    )
    parsed = ec.parse_env(plan.text)
    assert parsed["API_PORT"] == "8010" and parsed["WEB_PORT"] == "8090"
    assert parsed["BACKUP_HOST_DIR"] == "D:/Sao Luu/co2"
    assert parsed["DASK_WORKER_MEMORY"] == "6GiB"
    assert set(plan.updated) == {"API_PORT", "WEB_PORT", "BACKUP_HOST_DIR", "DASK_WORKER_MEMORY"}
    assert plan.kept == SECRETS  # chỉ đổi cài đặt, secret giữ nguyên
    assert plan.ports()["API_PORT"] == 8010 and plan.ports()["POSTGRES_PORT"] == 5555


def test_settings_uncomment_the_lines_of_the_example_in_place(repo):
    plan = _plan(repo, {"API_PORT": 8123})
    lines = plan.text.splitlines()
    assert "API_PORT=8123" in lines
    assert "# API_PORT=8000" not in lines
    assert lines.count("API_PORT=8123") == 1


def test_blank_and_none_settings_are_ignored(repo):
    _write_env(repo, _real_env_text(repo))
    plan = _plan(repo, {"API_PORT": None, "WEB_PORT": "  ", "BACKUP_HOST_DIR": ""})
    assert plan.updated == () and not plan.changed


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"API_PORT": "abc"}, "số nguyên"),
        ({"API_PORT": "0"}, "1 đến 65535"),
        ({"API_PORT": "70000"}, "1 đến 65535"),
        ({"DASK_WORKER_MEMORY": "nhieu"}, "DASK_WORKER_MEMORY"),
        ({"BACKUP_KEEP": "-1"}, "BACKUP_KEEP"),
        ({"SEAWEEDFS_TAG": "bad tag"}, "SEAWEEDFS_TAG"),
        ({"POSTGRES_PASSWORD": "x"}, "không được hỗ trợ"),
        ({"API_JWT_SECRET": "x"}, "không được hỗ trợ"),
    ],
)
def test_invalid_settings_raise(repo, settings, message):
    with pytest.raises(ec.EnvConfigError, match=message):
        _plan(repo, settings)


def test_duplicate_ports_are_rejected(repo):
    with pytest.raises(ec.EnvConfigError, match="trùng"):
        _plan(repo, {"API_PORT": 9000, "WEB_PORT": 9000})
    # trùng với cổng mặc định của biến không đặt trong tệp
    with pytest.raises(ec.EnvConfigError, match="trùng"):
        _plan(repo, {"API_PORT": 8081})  # WEB_PORT mặc định 8081


def test_invalid_port_already_in_file_is_reported_not_crashed(repo):
    _write_env(repo, _real_env_text(repo, S3_PORT="abc"))
    with pytest.raises(ec.EnvConfigError, match="S3_PORT"):
        _plan(repo)


def test_missing_required_compose_values_are_filled_in_existing_file(repo):
    _write_env(repo, "POSTGRES_PASSWORD=mat-khau-that-su\n")
    parsed = ec.parse_env(_plan(repo).text)
    assert parsed["POSTGRES_PASSWORD"] == "mat-khau-that-su"
    assert parsed["POSTGRES_USER"] == "co2"
    assert parsed["SEAWEEDFS_TAG"] == "latest"
    assert parsed["POSTGRES_PORT"] == "5433"


def test_existing_ports_and_tag_survive_when_not_overridden(repo):
    _write_env(repo, _real_env_text(repo))
    parsed = ec.parse_env(_plan(repo).text)
    assert parsed["POSTGRES_PORT"] == "5555" and parsed["SEAWEEDFS_TAG"] == "3.80"


# ---------------------------------------------------------------- ghi tệp
def test_write_creates_backup_only_when_content_changes(repo):
    env = repo / ".env"
    _write_env(repo, _real_env_text(repo))
    original = env.read_text(encoding="utf-8")
    plan = _plan(repo, {"API_PORT": 8099})
    ec.write_env_plan(plan)
    assert env.read_text(encoding="utf-8") == plan.text != original
    assert (repo / ".env.bak").read_text(encoding="utf-8") == original
    # chạy lại cùng cài đặt: idempotent, không đổi gì
    again = _plan(repo, {"API_PORT": 8099})
    assert not again.changed
    mtime = env.stat().st_mtime_ns
    ec.write_env_plan(again)
    assert env.stat().st_mtime_ns == mtime
    assert not list(repo.glob("*.tmp"))


def test_ensure_deploy_env_twice_is_stable(repo):
    first = ec.ensure_deploy_env(repo, {"WEB_PORT": 8090})
    second = ec.ensure_deploy_env(repo, {"WEB_PORT": 8090})
    assert first.generated == SECRETS
    assert second.kept == SECRETS and not second.changed
    assert ec.read_deploy_env(repo)["API_JWT_SECRET"] == first.values["API_JWT_SECRET"]


def test_bom_and_crlf_in_existing_file_are_tolerated(repo):
    text = _real_env_text(repo).replace("\n", "\r\n")
    (repo / ".env").write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    plan = _plan(repo)
    assert plan.kept == SECRETS and plan.values["POSTGRES_USER"] == "co2"


def test_missing_example_file_is_a_clear_error(tmp_path):
    with pytest.raises(ec.EnvConfigError, match=r"\.env\.example"):
        ec.plan_deploy_env(tmp_path)


def test_read_deploy_env_without_file(repo):
    assert ec.read_deploy_env(repo) == {}


# ---------------------------------------------------------------- Earthdata (.env gốc)
def test_earthdata_roundtrip_skips_blank_fields_and_keeps_other_keys(repo):
    (repo / ".env").write_text("GOSAT2_USER=u\nCDSAPI_KEY=k\n", encoding="utf-8")
    written = ec.save_earthdata(repo, username="nasa_user", password="p@ss", token="")
    assert written == ("EARTHDATA_USERNAME", "EARTHDATA_PASSWORD")
    assert ec.read_earthdata(repo) == {
        "EARTHDATA_USERNAME": "nasa_user",
        "EARTHDATA_PASSWORD": "p@ss",
    }
    other = ec.parse_env((repo / ".env").read_text(encoding="utf-8"))
    assert other["GOSAT2_USER"] == "u" and other["CDSAPI_KEY"] == "k"
    # trường rỗng không xóa giá trị cũ
    ec.save_earthdata(repo, token="tok")
    assert ec.read_earthdata(repo)["EARTHDATA_PASSWORD"] == "p@ss"
    assert ec.read_earthdata(repo)["EARTHDATA_TOKEN"] == "tok"


def test_earthdata_nothing_to_save_does_not_touch_the_filesystem(repo):
    assert ec.save_earthdata(repo, username="", password=None, token="  ") == ()
    assert not (repo / ".env").exists()
    assert ec.read_earthdata(repo) == {}


def test_earthdata_special_characters_survive_a_roundtrip(repo):
    password = "p#ss $word 'x' \\ end"
    # chứa cả ' và $ nên không thể biểu diễn an toàn: phải báo lỗi thay vì ghi sai
    with pytest.raises(ec.EnvConfigError):
        ec.save_earthdata(repo, password=password)
    assert not (repo / ".env").exists()
    ok = "p#ss $word \\ end"
    ec.save_earthdata(repo, password=ok)
    assert ec.read_earthdata(repo)["EARTHDATA_PASSWORD"] == ok


def test_earthdata_creates_backup_of_existing_env(repo):
    (repo / ".env").write_text("EARTHDATA_USERNAME=old\n", encoding="utf-8")
    ec.save_earthdata(repo, username="new")
    assert (repo / ".env.bak").read_text(encoding="utf-8") == "EARTHDATA_USERNAME=old\n"
    assert ec.read_earthdata(repo) == {"EARTHDATA_USERNAME": "new"}


# ---------------------------------------------------------------- tài khoản mọi nguồn (Earthdata, GOSAT-2, CDS)
def test_source_accounts_roundtrip_covers_gosat2_and_cds(repo):
    (repo / ".env").write_text("POSTGRES_PASSWORD=x\n", encoding="utf-8")
    written = ec.save_source_accounts(
        repo,
        {
            "GOSAT2_USER": "nies_user",
            "GOSAT2_PASSWORD": "pw",
            "CDSAPI_KEY": "0123-abcd",
            "CDSAPI_URL": "https://cds.climate.copernicus.eu/api",
            "EARTHDATA_TOKEN": "",  # rỗng: bỏ qua
        },
    )
    assert written == ("GOSAT2_USER", "GOSAT2_PASSWORD", "CDSAPI_KEY", "CDSAPI_URL")
    got = ec.read_source_accounts(repo)
    assert got["CDSAPI_URL"] == "https://cds.climate.copernicus.eu/api"
    assert got["GOSAT2_USER"] == "nies_user" and "EARTHDATA_TOKEN" not in got
    assert ec.parse_env((repo / ".env").read_text(encoding="utf-8"))["POSTGRES_PASSWORD"] == "x"


def test_source_accounts_reject_keys_outside_the_whitelist(repo):
    with pytest.raises(ec.EnvConfigError, match="POSTGRES_PASSWORD"):
        ec.save_source_accounts(repo, {"POSTGRES_PASSWORD": "x"})
    assert not (repo / ".env").exists()


def test_source_accounts_blank_does_not_touch_the_filesystem(repo):
    assert ec.save_source_accounts(repo, {"CDSAPI_KEY": " ", "GOSAT2_USER": None}) == ()
    assert not (repo / ".env").exists()
