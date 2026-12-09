"""desktop.core.local_ingest: nạp dữ liệu vệ tinh từ thư mục cục bộ (Runner giả, không cần Docker)."""

from __future__ import annotations

from datetime import date

import pytest

from desktop.core import local_ingest as li
from desktop.core.compose import CommandResult, ComposeError

STACK = ["postgres", "seaweedfs", "dask-scheduler", "dask-worker", "api"]


@pytest.fixture
def src(tmp_path):
    d = tmp_path / "du lieu"  # có dấu cách: đường dẫn host thật hay có
    (d / "oco2" / "2026").mkdir(parents=True)
    (d / "oco2" / "2026" / "oco2_LtCO2_260901_B11014Ar_x.nc4").write_bytes(b"a")
    (d / "oco2" / "2026" / "oco2_LtCO2_260902_B11014Ar_x.NC4").write_bytes(b"a")  # đuôi viết hoa
    (d / "gosat2").mkdir()
    (d / "gosat2" / "GOSAT2.h5").write_bytes(b"a")
    (d / "ghi_chu.txt").write_text("x")
    return d


def _opts(src, **kw):
    return li.LocalIngestOptions(src_dir=src, **kw)


def _run(runner, opts, **kw):
    events = []
    result = li.run_local_ingest(runner, opts, on_step=events.append, **kw)
    return result, events


def _run_once(runner):
    return [c for c in runner.calls if c[0] == "run_once"]


# ---------------------------------------------------------------- parse
@pytest.mark.parametrize(
    ("text", "expected"), [("", None), ("  ", None), ("2026-09-01", date(2026, 9, 1))]
)
def test_parse_day_accepts_blank_and_iso(text, expected):
    assert li.parse_day(text, "Từ ngày") == expected


@pytest.mark.parametrize("text", ["01/09/2026", "2026-13-01", "hôm nay"])
def test_parse_day_rejects_bad_format_and_names_the_field(text):
    with pytest.raises(li.LocalIngestError, match="Từ ngày"):
        li.parse_day(text, "Từ ngày")


def test_parse_limit():
    assert li.parse_limit("") is None
    assert li.parse_limit(" 25 ") == 25
    for bad in ("0", "-3", "abc", "1.5"):
        with pytest.raises(li.LocalIngestError):
            li.parse_limit(bad)


# ---------------------------------------------------------------- đếm tệp
def test_count_local_files_by_suffix_recursively_and_case_insensitive(src):
    count = li.count_local_files(src)
    assert (count.oco2, count.gosat2, count.total, count.truncated) == (2, 1, 3, False)
    assert count.for_source("oco2") == 2 and count.for_source("gosat2") == 1
    assert count.for_source("all") == 3
    assert "2 tệp .nc4" in count.describe() and "1 tệp .h5" in count.describe()


def test_count_local_files_tells_lite_sources_apart_by_name_prefix(tmp_path):
    d = tmp_path / "mix"
    d.mkdir()
    for name in (
        "oco2_LtCO2_260901_B11014Ar_x.nc4",
        "acos_LtCO2_260901_v300301_B11.0_x.nc4",
        "acos_LtCO2_260902_v300301_B11.0_x.nc4",
        "oco3_LtCO2_260901_B11080Ar_x.nc4",
        "la.nc4",  # tên lạ: giữ hành vi cũ (OCO-2)
    ):
        (d / name).write_bytes(b"a")
    count = li.count_local_files(d)
    assert (count.oco2, count.acos, count.oco3, count.gosat2) == (2, 2, 1, 0)
    assert count.total == 5 and count.for_source("acos") == 2
    text = count.describe()
    assert "2 tệp .nc4 (ACOS GOSAT)" in text and "1 tệp .nc4 (OCO-3)" in text
    assert "0 tệp .h5 (GOSAT-2)" in text  # OCO-2/GOSAT-2 luôn hiện


def test_source_choices_cover_every_sounding_source():
    assert [k for k, _ in li.SOURCE_CHOICES] == ["all", "oco2", "gosat2", "acos", "oco3"]


def test_count_local_files_stops_at_cap(src):
    count = li.count_local_files(src, max_files=2)
    assert count.truncated and count.total == 2
    assert count.describe().count("+") == 2


def test_count_local_files_rejects_non_directory(tmp_path):
    with pytest.raises(li.LocalIngestError, match="Không phải thư mục"):
        li.count_local_files(tmp_path / "khong-co")


# ---------------------------------------------------------------- kiểm tùy chọn
def test_validate_accepts_defaults(src):
    li.validate_options(_opts(src))


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"version": "v11.2r"}, "một nguồn cụ thể"),
        ({"start": date(2026, 9, 5), "end": date(2026, 9, 1)}, "trước hoặc bằng"),
        ({"limit": 0}, "lớn hơn 0"),
        ({"source": "modis"}, "Nguồn không hợp lệ"),
    ],
)
def test_validate_rejects_bad_options(src, kw, message):
    with pytest.raises(li.LocalIngestError, match=message):
        li.validate_options(_opts(src, **kw))


def test_validate_requires_existing_directory(tmp_path):
    with pytest.raises(li.LocalIngestError, match="Không phải thư mục"):
        li.validate_options(_opts(tmp_path / "khong-co"))
    with pytest.raises(li.LocalIngestError, match="Chưa chọn"):
        li.validate_options(li.LocalIngestOptions(src_dir=""))


def test_version_allowed_with_a_single_source(src):
    li.validate_options(_opts(src, source="oco2", version="v11.2r"))


# ---------------------------------------------------------------- dựng lệnh
def test_build_command_minimal(src):
    assert li.build_command(_opts(src)) == [
        "python", "-m", "co2.ingestion", "local", "--src", li.LOCAL_MOUNT, "--source", "all",
    ]  # fmt: skip


def test_build_command_with_every_option(src):
    cmd = li.build_command(
        _opts(
            src,
            source="oco2",
            start=date(2026, 9, 1),
            end=date(2026, 9, 30),
            limit=50,
            version=" v11.2r ",
            retry_rejected=True,
            process=True,
        )
    )
    assert cmd[:4] == ["python", "-m", "co2.ingestion", "local"]
    tail = cmd[4:]
    assert tail == [
        "--src", li.LOCAL_MOUNT, "--source", "oco2",
        "--start", "2026-09-01", "--end", "2026-09-30",
        "--limit", "50", "--version", "v11.2r",
        "--retry-rejected", "--process", "--dask-address", li.DASK_ADDRESS,
    ]  # fmt: skip


def test_build_command_process_without_dask_runs_sequentially(src):
    cmd = li.build_command(_opts(src, process=True, use_dask=False))
    assert "--process" in cmd and "--dask-address" not in cmd


def test_build_command_dry_run_never_processes(src):
    cmd = li.build_command(_opts(src, dry_run=True, process=True))
    assert "--dry-run" in cmd and "--process" not in cmd and "--dask-address" not in cmd


def test_required_services(src):
    assert li.required_services(_opts(src)) == ("postgres", "seaweedfs")
    assert li.required_services(_opts(src, process=True)) == (
        "postgres", "seaweedfs", "dask-scheduler", "dask-worker",
    )  # fmt: skip
    assert li.required_services(_opts(src, process=True, use_dask=False)) == (
        "postgres",
        "seaweedfs",
    )
    assert li.required_services(_opts(src, process=True, dry_run=True)) == (
        "postgres",
        "seaweedfs",
    )


# ---------------------------------------------------------------- luồng chạy
def test_run_happy_path(fake_runner, src):
    fake_runner.running = STACK
    fake_runner.queue("run_once", CommandResult(0, stdout="[local] x\n  đăng ký mới 2\n"))
    result, _events = _run(fake_runner, _opts(src, source="oco2"))

    assert result.ok and result.exit_code == 0 and not result.has_problems
    assert result.error is None and "đăng ký mới 2" in result.output_tail
    assert fake_runner.kinds() == ["ps", "run_once"]
    ((_, service, command, kw),) = _run_once(fake_runner)
    assert service == li.INGEST_SERVICE == "dask-worker"
    assert command == li.build_command(_opts(src, source="oco2"))
    # thư mục host gắn chỉ đọc, đường dẫn dạng posix, có cả dấu cách
    (volume,) = kw["volumes"]
    host, mount, mode = volume.rsplit(":", 2)
    assert host.endswith("/du lieu") and "\\" not in host
    assert (mount, mode) == (li.LOCAL_MOUNT, "ro")
    assert [e.step for e in result.steps] == ["kiểm tra", "nạp tệp"]


def test_run_passes_on_line_to_runner(fake_runner, src):
    fake_runner.running = STACK
    lines = []
    _run(fake_runner, _opts(src), on_line=lines.append)
    assert _run_once(fake_runner)[0][3]["on_line"] == lines.append


def test_dry_run_uses_its_own_step_name(fake_runner, src):
    fake_runner.running = ["postgres", "seaweedfs"]
    result, _ = _run(fake_runner, _opts(src, dry_run=True))
    assert result.ok and [e.step for e in result.steps] == ["kiểm tra", "quét thử"]
    assert "--dry-run" in _run_once(fake_runner)[0][2]


def test_run_fails_before_docker_when_options_invalid(fake_runner, src):
    result, _ = _run(fake_runner, _opts(src, version="v1"))
    assert not result.ok and result.failed_step == "kiểm tra"
    assert "một nguồn cụ thể" in result.error
    assert fake_runner.calls == []  # chưa chạm Docker


def test_run_requires_running_stack(fake_runner, src):
    fake_runner.running = ["api"]
    result, _ = _run(fake_runner, _opts(src))
    assert not result.ok and result.failed_step == "kiểm tra"
    assert "postgres" in result.error and "seaweedfs" in result.error and "Bước 4" in result.error
    assert _run_once(fake_runner) == []


def test_process_with_dask_requires_dask_services(fake_runner, src):
    fake_runner.running = ["postgres", "seaweedfs"]
    result, _ = _run(fake_runner, _opts(src, process=True))
    assert not result.ok and "dask-scheduler" in result.error and "dask-worker" in result.error
    # tắt Dask thì không đòi
    result, _ = _run(fake_runner, _opts(src, process=True, use_dask=False))
    assert result.ok


def test_exit_code_1_is_reported_as_partial_not_ok(fake_runner, src):
    fake_runner.running = STACK
    fake_runner.queue("run_once", CommandResult(1, stdout="  REJECTED a.nc4: thiếu biến\n"))
    result, _ = _run(fake_runner, _opts(src))
    assert not result.ok and result.has_problems and result.exit_code == 1
    assert result.failed_step is None  # không phải lỗi hạ tầng: các tệp còn lại đã nạp
    assert "REJECTED" in result.error and result.warnings
    assert [e.step for e in result.steps] == ["kiểm tra", "nạp tệp"]


def test_exit_code_2_is_bad_arguments(fake_runner, src):
    fake_runner.running = STACK
    fake_runner.queue("run_once", CommandResult(2, stderr="LỖI: không phải thư mục: /tmp/x"))
    result, _ = _run(fake_runner, _opts(src))
    assert not result.ok and result.failed_step == "nạp tệp" and result.exit_code == 2
    assert "Tham số không hợp lệ" in result.error and "không phải thư mục" in result.error


def test_docker_failure_is_reported_with_tail(fake_runner, src):
    fake_runner.running = STACK
    fake_runner.queue("run_once", CommandResult(125, stderr="no such image: co2-airflow:local"))
    result, _ = _run(fake_runner, _opts(src))
    assert not result.ok and result.failed_step == "nạp tệp" and result.exit_code == 125
    assert "mã thoát 125" in result.error and "co2-airflow" in result.error


def test_timeout_is_a_failure(fake_runner, src):
    fake_runner.running = STACK
    fake_runner.queue("run_once", CommandResult(-15, timed_out=True))
    result, _ = _run(fake_runner, _opts(src))
    assert not result.ok and "quá thời gian" in result.error


def test_cancel_during_run(fake_runner, src):
    fake_runner.running = STACK
    fake_runner.queue("run_once", CommandResult(-1, cancelled=True))
    result, _ = _run(fake_runner, _opts(src))
    assert result.cancelled and not result.ok and result.error == "Đã hủy"


def test_compose_error_while_checking_services(fake_runner, src):
    def boom(**kw):
        raise ComposeError("Không tìm thấy lệnh `docker`")

    fake_runner.ps = boom
    result, _ = _run(fake_runner, _opts(src))
    assert not result.ok and result.failed_step == "kiểm tra" and "docker" in result.error
