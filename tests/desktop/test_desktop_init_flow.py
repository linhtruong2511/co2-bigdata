"""desktop.core.init_flow: luồng restore từ backup và khởi tạo trắng (Runner giả, không cần Docker)."""

from __future__ import annotations

from pathlib import Path

import pytest

from desktop.core import init_flow as flow
from desktop.core.compose import CommandResult, HealthStatus, WaitResult

SNAP = "20261209T080000Z"
HEALTH_OK = HealthStatus(True, "postgres=ok, s3=ok", 1, 0.1)


def _ok_health(url, timeout_s, should_cancel=None):
    _ok_health.calls.append((url, timeout_s))
    return HEALTH_OK


_ok_health.calls = []


@pytest.fixture(autouse=True)
def _reset_health_calls():
    _ok_health.calls.clear()


@pytest.fixture
def backup(make_backup):
    return make_backup(
        snapshots={SNAP: {"co2": b"co2-dump", "airflow": b"af-dump", "mlflow": b"ml-dump"}},
        buckets={
            "processed": {"grid/a": b"12345"},
            "raw": {"oco2/x.nc4": b"1234567890"},
        },
        index_only={"products": {"p": 5}},  # có chỉ mục nhưng không có tệp trên đĩa
    )


def _opts(backup, **kw):
    kw.setdefault("host_backup_dir", Path("Z:/mot/thu-muc/khac"))
    return flow.RestoreOptions(backup_dir=backup, **kw)


def _restore(runner, opts, **kw):
    events: list[flow.StepEvent] = []
    result = flow.restore_from_backup(
        runner, opts, on_step=events.append, health_waiter=_ok_health, **kw
    )
    return result, events


def _run_once_cmds(runner):
    return [c[2] for c in runner.calls if c[0] == "run_once"]


# ---------------------------------------------------------------- restore: đường chính
def test_restore_happy_path_runs_every_step_in_order(fake_runner, backup):
    fake_runner.running = ["postgres", "api", "airflow-scheduler", "airflow-apiserver", "web"]
    opts = _opts(
        backup, databases=("airflow", "co2"), buckets=("processed", "raw"), overwrite_files=True
    )
    result, _ = _restore(fake_runner, opts)

    assert result.ok and not result.cancelled and result.error is None
    assert fake_runner.kinds() == [
        "up",  # hạ tầng
        "wait",
        "ps",  # tìm dịch vụ cần dừng
        "stop",
        "run_once",  # co2
        "run_once",  # airflow
        "run_once",  # files
        "up",  # toàn bộ stack
    ]
    infra_up = fake_runner.calls[0][1]
    assert tuple(infra_up["services"]) == ("postgres", "seaweedfs", "s3-init")
    wait = fake_runner.calls[1][1]
    assert wait["running"] == ("postgres", "seaweedfs") and wait["completed"] == ("s3-init",)
    # chỉ dừng api và airflow-*, không dừng postgres/web
    assert fake_runner.calls[3][1] == ["api", "airflow-scheduler", "airflow-apiserver"]
    assert fake_runner.calls[-1][1] == {"on_line": None}  # up toàn bộ stack: không giới hạn dịch vụ
    assert _ok_health.calls == [(flow.DEFAULT_API_URL, 180.0)]
    assert [e.step for e in result.steps][-1] == "chờ API"
    assert all(e.status in (flow.STEP_OK, flow.STEP_SKIP) for e in result.steps)


def test_restore_db_commands_are_exact_and_use_replace_yes(fake_runner, backup):
    opts = _opts(backup, databases=("co2", "airflow", "mlflow"), buckets=())
    result, _ = _restore(fake_runner, opts)
    assert result.ok
    cmds = _run_once_cmds(fake_runner)
    for cmd, db in zip(cmds, ("co2", "airflow", "mlflow"), strict=True):
        assert cmd == [
            "python", "-m", "co2.backup", "--dir", flow.SOURCE_MOUNT,
            "db", "restore", "--snapshot", SNAP, "--database", db, "--target", db, "--replace", "--yes",
        ]  # fmt: skip
    # tất cả chạy trong service `api`, không kéo dependency
    assert {c[1] for c in fake_runner.calls if c[0] == "run_once"} == {"api"}


def test_restore_uses_databases_in_canonical_order_regardless_of_selection_order(
    fake_runner, backup
):
    opts = _opts(backup, databases=("mlflow", "airflow", "co2"), buckets=())
    _restore(fake_runner, opts)
    order = [c[c.index("--database") + 1] for c in _run_once_cmds(fake_runner)]
    assert order == ["co2", "airflow", "mlflow"]


def test_restore_files_command_lists_buckets_and_overwrite(fake_runner, backup):
    opts = _opts(backup, databases=(), buckets=("processed", "raw"), overwrite_files=True)
    result, _ = _restore(fake_runner, opts)
    assert result.ok
    (cmd,) = _run_once_cmds(fake_runner)
    assert cmd == [
        "python", "-m", "co2.backup", "--dir", flow.SOURCE_MOUNT,
        "files", "restore", "--bucket", "processed", "--bucket", "raw", "--overwrite", "--yes",
    ]  # fmt: skip
    # chỉ khôi phục tệp: không cần dừng dịch vụ
    assert "stop" not in fake_runner.kinds() and "ps" not in fake_runner.kinds()


def test_restore_files_without_overwrite_flag(fake_runner, backup):
    _restore(fake_runner, _opts(backup, databases=(), buckets=("processed",)))
    (cmd,) = _run_once_cmds(fake_runner)
    assert "--overwrite" not in cmd and cmd[-1] == "--yes"


def test_restore_uses_latest_snapshot_that_has_the_selected_databases(fake_runner, make_backup):
    older = "20261201T080000Z"
    root = make_backup(snapshots={older: {"co2": b"a", "airflow": b"b"}, SNAP: {"co2": b"c"}})
    result, _ = _restore(fake_runner, _opts(root, databases=("co2", "airflow"), buckets=()))
    assert result.ok
    assert all(older in c for c in _run_once_cmds(fake_runner))


def test_restore_honours_an_explicit_snapshot(fake_runner, make_backup):
    older = "20261201T080000Z"
    root = make_backup(snapshots={older: {"co2": b"a"}, SNAP: {"co2": b"c"}})
    _restore(fake_runner, _opts(root, snapshot_id=older, buckets=()))
    assert older in _run_once_cmds(fake_runner)[0]


# ---------------------------------------------------------------- thư mục backup nguồn
def test_same_dir_as_backup_host_dir_reuses_the_builtin_mount(fake_runner, backup):
    opts = _opts(backup, databases=("co2",), buckets=(), host_backup_dir=backup)
    _restore(fake_runner, opts)
    call = next(c for c in fake_runner.calls if c[0] == "run_once")
    assert call[3]["volumes"] == []
    assert "--dir" not in call[2] and call[2][:3] == ["python", "-m", "co2.backup"]


def test_different_dir_is_mounted_separately_and_passed_with_dir(fake_runner, backup):
    opts = _opts(backup, databases=("co2",), buckets=())
    _restore(fake_runner, opts)
    call = next(c for c in fake_runner.calls if c[0] == "run_once")
    assert call[3]["volumes"] == [f"{backup.resolve().as_posix()}:{flow.SOURCE_MOUNT}"]
    assert call[2][3:5] == ["--dir", flow.SOURCE_MOUNT]
    # không bao giờ đè điểm gắn /backups của service api
    assert not any(v.endswith(":/backups") for v in call[3]["volumes"])


def test_host_backup_dir_is_read_from_deploy_env(fake_runner, repo, backup):
    (repo / "deploy" / ".env").write_bytes(f"BACKUP_HOST_DIR={backup.as_posix()}\n".encode())
    opts = flow.RestoreOptions(backup_dir=backup, databases=("co2",), buckets=())
    result, _ = _restore(fake_runner, opts)
    assert result.ok
    call = next(c for c in fake_runner.calls if c[0] == "run_once")
    assert call[3]["volumes"] == []


def test_default_host_backup_dir_is_repo_backups(fake_runner, repo):
    default = repo / "backups"
    assert flow._same_dir(flow.effective_backup_host_dir(fake_runner), default)
    (repo / "deploy" / ".env").write_bytes(b"BACKUP_HOST_DIR=D:/o-khac/co2\n")
    assert flow.effective_backup_host_dir(fake_runner) == Path("D:/o-khac/co2")


def test_relative_backup_host_dir_is_relative_to_compose_dir(fake_runner, repo):
    (repo / "deploy" / ".env").write_bytes(b"BACKUP_HOST_DIR=../sao-luu\n")
    assert flow._same_dir(flow.effective_backup_host_dir(fake_runner), repo / "sao-luu")


# ---------------------------------------------------------------- dừng dịch vụ
def test_no_running_blockers_skips_the_stop_step(fake_runner, backup):
    fake_runner.running = ["postgres", "seaweedfs", "web"]
    result, _ = _restore(fake_runner, _opts(backup, databases=("co2",), buckets=()))
    assert result.ok and "stop" not in fake_runner.kinds()
    skipped = [e for e in result.steps if e.status == flow.STEP_SKIP]
    assert [e.step for e in skipped] == ["dừng dịch vụ"]


def test_restoring_only_mlflow_does_not_stop_anything(fake_runner, backup):
    fake_runner.running = ["api", "airflow-scheduler"]
    result, _ = _restore(fake_runner, _opts(backup, databases=("mlflow",), buckets=()))
    assert result.ok and "ps" not in fake_runner.kinds() and "stop" not in fake_runner.kinds()


def test_airflow_restore_warns_about_the_fernet_key(fake_runner, backup):
    result, _ = _restore(fake_runner, _opts(backup, databases=("airflow",), buckets=()))
    assert any("AIRFLOW_FERNET_KEY" in w for w in result.warnings)
    result2, _ = _restore(fake_runner, _opts(backup, databases=("co2",), buckets=()))
    assert result2.warnings == []


# ---------------------------------------------------------------- restore: kiểm tra đầu vào
@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"databases": (), "buckets": ()}, "Chưa chọn"),
        ({"databases": ("khac",)}, "không được hỗ trợ"),
        ({"databases": (), "buckets": ("products",)}, "không có dữ liệu"),  # chỉ có chỉ mục
        ({"databases": (), "buckets": ("models",)}, "không có dữ liệu"),
        ({"snapshot_id": "20200101T000000Z"}, "Không có snapshot"),
    ],
)
def test_invalid_selection_fails_before_touching_docker(fake_runner, backup, kwargs, message):
    result, events = _restore(fake_runner, _opts(backup, **kwargs))
    assert not result.ok and result.failed_step == "kiểm tra"
    assert message in result.error
    assert fake_runner.calls == []
    assert events[-1].status == flow.STEP_ERROR


def test_missing_backup_directory_fails_early(fake_runner, tmp_path):
    result, _ = _restore(fake_runner, _opts(tmp_path / "khong-co"))
    assert not result.ok and "không tồn tại" in result.error and fake_runner.calls == []


def test_selecting_a_database_that_no_snapshot_has_fails(fake_runner, make_backup):
    root = make_backup(snapshots={SNAP: {"co2": b"x"}})
    result, _ = _restore(fake_runner, _opts(root, databases=("co2", "airflow"), buckets=()))
    assert not result.ok and "airflow" in result.error and fake_runner.calls == []


def test_snapshot_with_a_corrupt_dump_is_refused(fake_runner, make_backup):
    root = make_backup(snapshots={SNAP: {"co2": b"12345678"}})
    (root / "db" / SNAP / "co2.dump").write_bytes(b"x")
    result, _ = _restore(fake_runner, _opts(root, snapshot_id=SNAP, buckets=()))
    assert not result.ok and "thiếu hoặc hỏng" in result.error and fake_runner.calls == []


def test_precomputed_scan_is_used_instead_of_rescanning(fake_runner, backup, monkeypatch):
    from desktop.core import backup_inspect

    scan = backup_inspect.scan_backup_dir(backup)
    monkeypatch.setattr(
        flow.backup_inspect, "scan_backup_dir", lambda *a, **k: pytest.fail("không được quét lại")
    )
    result, _ = _restore(fake_runner, _opts(backup, buckets=()), scan=scan)
    assert result.ok


# ---------------------------------------------------------------- restore: lỗi giữa chừng
def test_failed_db_restore_stops_the_flow_and_reports_the_step(fake_runner, backup):
    fake_runner.queue("run_once", CommandResult(1, stderr="pg_restore: lỗi nặng\n"))
    result, events = _restore(
        fake_runner, _opts(backup, databases=("co2", "airflow"), buckets=("processed",))
    )
    assert not result.ok and result.failed_step == "khôi phục CSDL co2"
    assert "pg_restore: lỗi nặng" in result.error and "mã thoát 1" in result.error
    assert fake_runner.kinds().count("run_once") == 1  # airflow, files và up toàn bộ không chạy
    assert fake_runner.kinds()[-1] != "up"
    assert events[-1].status == flow.STEP_ERROR
    assert _ok_health.calls == []


def test_failed_infrastructure_start(fake_runner, backup):
    fake_runner.queue("up", CommandResult(1, stderr="port is already allocated"))
    result, _ = _restore(fake_runner, _opts(backup, databases=("co2",), buckets=()))
    assert result.failed_step == "hạ tầng" and "port is already allocated" in result.error
    assert "run_once" not in fake_runner.kinds()


def test_infrastructure_never_becomes_ready(fake_runner, backup):
    fake_runner.wait_result = WaitResult(
        False, "Quá 180s mà chưa sẵn sàng: postgres", ("postgres",)
    )
    result, _ = _restore(fake_runner, _opts(backup, databases=("co2",), buckets=()))
    assert result.failed_step == "hạ tầng" and "postgres" in result.error
    assert "run_once" not in fake_runner.kinds()


def test_failed_stop_aborts_before_dropping_databases(fake_runner, backup):
    fake_runner.running = ["api"]
    fake_runner.queue("stop", CommandResult(1, stderr="không dừng được"))
    result, _ = _restore(fake_runner, _opts(backup, databases=("co2",), buckets=()))
    assert result.failed_step == "dừng dịch vụ" and "run_once" not in fake_runner.kinds()


def test_failed_files_restore(fake_runner, backup):
    fake_runner.queue("run_once", CommandResult(2, stderr="S3 từ chối"))
    result, _ = _restore(fake_runner, _opts(backup, databases=(), buckets=("processed",)))
    assert result.failed_step == "khôi phục tệp S3" and "S3 từ chối" in result.error


def test_timeout_is_reported_as_such(fake_runner, backup):
    fake_runner.queue("run_once", CommandResult(-1, timed_out=True))
    result, _ = _restore(fake_runner, _opts(backup, databases=("co2",), buckets=()))
    assert "quá thời gian" in result.error


def test_health_failure_is_the_last_step(fake_runner, backup):
    def bad_health(url, timeout_s, should_cancel=None):
        return HealthStatus(False, "Quá 180s: postgres=ok, s3=error", 90, 180.0)

    result = flow.restore_from_backup(
        fake_runner, _opts(backup, databases=("co2",), buckets=()), health_waiter=bad_health
    )
    assert not result.ok and result.failed_step == "chờ API" and "s3=error" in result.error
    assert fake_runner.kinds()[-1] == "up"


def test_cancel_during_a_command_stops_the_flow(fake_runner, backup):
    fake_runner.cancel_after = "run_once"
    fake_runner.queue("run_once", CommandResult(-1, cancelled=True))
    result, events = _restore(
        fake_runner, _opts(backup, databases=("co2", "airflow"), buckets=("processed",))
    )
    assert result.cancelled and not result.ok and result.error == "Đã hủy"
    assert result.failed_step == "khôi phục CSDL co2"
    assert fake_runner.kinds().count("run_once") == 1
    assert events[-1].status == flow.STEP_ERROR


def test_cancel_between_steps_prevents_the_next_step(fake_runner, backup):
    fake_runner.cancel_after = "up"  # đặt cờ hủy ngay sau khi hạ tầng khởi động
    result, _ = _restore(fake_runner, _opts(backup, databases=("co2",), buckets=()))
    assert result.cancelled and "run_once" not in fake_runner.kinds()


def test_cancel_during_the_health_wait(fake_runner, backup):
    def cancelling_health(url, timeout_s, should_cancel=None):
        fake_runner.cancelled = True
        return HealthStatus(False, "Đã hủy")

    result = flow.restore_from_backup(
        fake_runner, _opts(backup, databases=("co2",), buckets=()), health_waiter=cancelling_health
    )
    assert result.cancelled and result.failed_step == "chờ API"


def test_stale_cancel_flag_from_a_previous_job_is_cleared(fake_runner, backup):
    fake_runner.cancelled = True
    result, _ = _restore(fake_runner, _opts(backup, databases=("co2",), buckets=()))
    assert result.ok


def test_restore_is_idempotent_when_run_twice(fake_runner, backup):
    opts = _opts(backup, databases=("co2",), buckets=("processed",))
    first, _ = _restore(fake_runner, opts)
    n = len(fake_runner.calls)
    second, _ = _restore(fake_runner, opts)
    assert first.ok and second.ok
    assert len(fake_runner.calls) == 2 * n  # cùng chuỗi lệnh, không tích lũy trạng thái


def test_step_callback_receives_start_and_end_events(fake_runner, backup):
    result, events = _restore(fake_runner, _opts(backup, databases=("co2",), buckets=()))
    starts = [e.step for e in events if e.status == flow.STEP_START]
    ends = [e.step for e in events if e.status != flow.STEP_START]
    assert starts == ends  # mỗi bước bắt đầu đều có kết thúc, đúng thứ tự
    assert [e.step for e in result.steps] == ends


def test_on_line_is_forwarded_to_every_command(fake_runner, backup):
    lines = []
    flow.restore_from_backup(
        fake_runner,
        _opts(backup, databases=("co2",), buckets=("processed",)),
        on_line=lines.append,
        health_waiter=_ok_health,
    )
    for call in fake_runner.calls:
        if call[0] in ("up", "run_once"):
            kw = call[1] if call[0] == "up" else call[3]
            assert kw["on_line"] == lines.append


# ---------------------------------------------------------------- init_fresh
def _fresh(runner, opts=None, **kw):
    events: list[flow.StepEvent] = []
    result = flow.init_fresh(runner, opts, on_step=events.append, health_waiter=_ok_health, **kw)
    return result, events


def test_fresh_init_brings_up_migrates_then_waits(fake_runner):
    result, events = _fresh(fake_runner)
    assert result.ok and result.warnings == []
    assert fake_runner.kinds() == ["up", "exec"]
    up_kwargs = fake_runner.calls[0][1]
    assert up_kwargs["build"] is False and up_kwargs["dask_workers"] == 1
    assert "services" not in up_kwargs
    _, service, command, _ = fake_runner.calls[1]
    assert service == "api" and command == ["alembic", "upgrade", "head"]
    assert [e.step for e in result.steps] == ["khởi động hệ thống", "migration", "chờ API"]
    assert _ok_health.calls == [(flow.DEFAULT_API_URL, 180.0)]
    assert events[0].status == flow.STEP_START


def test_fresh_init_forwards_build_and_worker_count(fake_runner):
    _fresh(
        fake_runner,
        flow.FreshOptions(build=True, dask_workers=4, api_base_url="http://127.0.0.1:8010"),
    )
    up_kwargs = fake_runner.calls[0][1]
    assert up_kwargs["build"] is True and up_kwargs["dask_workers"] == 4
    assert _ok_health.calls == [("http://127.0.0.1:8010", 180.0)]


def test_fresh_init_failure_in_up_skips_everything_else(fake_runner):
    fake_runner.queue("up", CommandResult(1, stderr="build lỗi"))
    result, _ = _fresh(fake_runner)
    assert result.failed_step == "khởi động hệ thống" and "build lỗi" in result.error
    assert fake_runner.kinds() == ["up"]


def test_fresh_init_migration_failure(fake_runner):
    fake_runner.queue("exec", CommandResult(1, stderr="alembic: không kết nối được"))
    result, _ = _fresh(fake_runner)
    assert result.failed_step == "migration" and "alembic" in result.error
    assert _ok_health.calls == []


def test_fresh_init_with_stations_mounts_readonly_and_runs_ingest_then_process(fake_runner, repo):
    stations = repo / "stations"
    stations.mkdir()
    (stations / "tram_1.csv").write_text("a,b\n1,2\n")
    result, _ = _fresh(fake_runner, flow.FreshOptions(include_stations=True))
    assert result.ok
    assert fake_runner.kinds() == ["up", "exec", "run_once", "run_once"]
    ingest, process = fake_runner.calls[2], fake_runner.calls[3]
    assert ingest[2] == ["python", "-m", "co2.stations", "ingest", "--src", "/tmp/stations"]
    assert ingest[3]["volumes"] == [f"{stations.resolve().as_posix()}:/tmp/stations:ro"]
    assert process[2] == ["python", "-m", "co2.stations", "process"]
    assert [e.step for e in result.steps].count("nạp dữ liệu trạm") == 1


def test_fresh_init_with_custom_stations_dir(fake_runner, tmp_path):
    other = tmp_path / "du-lieu-tram"
    other.mkdir()
    (other / "x.csv").write_text("a\n")
    _fresh(fake_runner, flow.FreshOptions(include_stations=True, stations_dir=other))
    assert fake_runner.calls[2][3]["volumes"][0].startswith(other.resolve().as_posix())


def test_fresh_init_skips_stations_when_directory_is_missing_or_empty(fake_runner, repo):
    result, _ = _fresh(fake_runner, flow.FreshOptions(include_stations=True))
    assert result.ok and fake_runner.kinds() == ["up", "exec"]
    assert any("stations" in w for w in result.warnings)
    assert [e.status for e in result.steps if e.step == "nạp dữ liệu trạm"] == [flow.STEP_SKIP]
    (repo / "stations").mkdir()
    (repo / "stations" / "ghi-chu.txt").write_text("không phải CSV")
    fake_runner.calls.clear()
    result2, _ = _fresh(fake_runner, flow.FreshOptions(include_stations=True))
    assert result2.ok and fake_runner.kinds() == ["up", "exec"]


def test_fresh_init_without_include_stations_ignores_the_directory(fake_runner, repo):
    (repo / "stations").mkdir()
    (repo / "stations" / "a.csv").write_text("a\n")
    _fresh(fake_runner)
    assert fake_runner.kinds() == ["up", "exec"]


def test_fresh_init_stations_failure_in_ingest_or_process(fake_runner, repo):
    (repo / "stations").mkdir()
    (repo / "stations" / "a.csv").write_text("a\n")
    fake_runner.queue("run_once", CommandResult(1, stderr="ingest lỗi"))
    result, _ = _fresh(fake_runner, flow.FreshOptions(include_stations=True))
    assert result.failed_step == "nạp dữ liệu trạm" and "ingest" in result.error
    assert fake_runner.kinds().count("run_once") == 1 and _ok_health.calls == []

    fake_runner.calls.clear()
    fake_runner.queue("run_once", CommandResult(0), CommandResult(1, stderr="process lỗi"))
    result, _ = _fresh(fake_runner, flow.FreshOptions(include_stations=True))
    assert "process" in result.error and "Xử lý dữ liệu trạm" in result.error


def test_fresh_init_can_be_cancelled(fake_runner):
    fake_runner.cancel_after = "up"
    fake_runner.queue("up", CommandResult(-1, cancelled=True))
    result, _ = _fresh(fake_runner)
    assert result.cancelled and fake_runner.kinds() == ["up"]


def test_fresh_init_is_idempotent_when_run_twice(fake_runner):
    first, _ = _fresh(fake_runner)
    second, _ = _fresh(fake_runner)
    assert first.ok and second.ok
    assert fake_runner.kinds() == ["up", "exec"] * 2
