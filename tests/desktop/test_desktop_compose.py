"""desktop.core.compose: tìm compose file, chạy lệnh có streaming/hủy, parse `ps`, chờ health (Popen giả)."""

from __future__ import annotations

import json
import threading
import urllib.error

import pytest

from desktop.core import compose as cp


# ---------------------------------------------------------------- tìm compose file
def test_find_compose_file_in_deploy(repo):
    assert cp.find_compose_file(repo) == (repo / "deploy" / "docker-compose.yml").resolve()


def test_find_compose_file_falls_back_to_repo_root(tmp_path):
    (tmp_path / "docker-compose.yml").write_text("services: {}\n")
    assert cp.find_compose_file(tmp_path) == (tmp_path / "docker-compose.yml").resolve()


def test_find_compose_file_prefers_deploy_over_root(repo):
    (repo / "docker-compose.yml").write_text("services: {}\n")
    assert cp.find_compose_file(repo).parent.name == "deploy"


def test_find_compose_file_raises_with_the_places_it_tried(tmp_path):
    with pytest.raises(cp.ComposeNotFound) as exc:
        cp.find_compose_file(tmp_path)
    assert "docker-compose.yml" in str(exc.value) and str(tmp_path) in str(exc.value)


def test_find_compose_file_without_any_root_raises():
    with pytest.raises(cp.ComposeNotFound):
        cp.find_compose_file(None)


def test_frozen_executable_looks_next_to_the_exe_and_in_meipass(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    (bundle / "deploy").mkdir(parents=True)
    (bundle / "deploy" / "docker-compose.yml").write_text("services: {}\n")
    exe_dir = tmp_path / "app"
    exe_dir.mkdir()
    monkeypatch.setattr(cp.sys, "frozen", True, raising=False)
    monkeypatch.setattr(cp.sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(cp.sys, "executable", str(exe_dir / "co2-setup.exe"))
    assert (
        cp.find_compose_file(tmp_path / "khong-co")
        == (bundle / "deploy" / "docker-compose.yml").resolve()
    )
    # exe đặt cạnh thư mục deploy
    (exe_dir / "deploy").mkdir()
    (exe_dir / "deploy" / "docker-compose.yml").write_text("services: {}\n")
    monkeypatch.setattr(cp.sys, "_MEIPASS", str(tmp_path / "trong"), raising=False)
    assert cp.find_compose_file(None).parent.parent == exe_dir.resolve()


def test_runner_rejects_missing_explicit_compose_file(tmp_path):
    with pytest.raises(cp.ComposeNotFound):
        cp.ComposeRunner(compose_file=tmp_path / "khong-co.yml")


# ---------------------------------------------------------------- parse ps
PS_ITEMS = [
    {
        "Service": "postgres",
        "Name": "co2-platform-postgres-1",
        "State": "running",
        "Health": "healthy",
    },
    {"Service": "s3-init", "Name": "co2-platform-s3-init-1", "State": "exited", "ExitCode": 0},
    {"Service": "api", "State": "Running", "Health": "", "ExitCode": "x", "Status": "Up 1 minute"},
]


def test_parse_ps_array_format():
    got = cp.parse_ps_output(json.dumps(PS_ITEMS))
    assert [s.service for s in got] == ["postgres", "s3-init", "api"]
    assert got[0].ready and got[0].running and not got[0].completed
    assert got[1].completed and not got[1].running
    assert got[2].state == "running" and got[2].exit_code == 0 and got[2].ready
    assert got[2].status == "Up 1 minute"


def test_parse_ps_ndjson_format():
    text = "\n".join(json.dumps(i) for i in PS_ITEMS) + "\n"
    assert [s.service for s in cp.parse_ps_output(text)] == ["postgres", "s3-init", "api"]


def test_parse_ps_single_object_and_empty():
    assert len(cp.parse_ps_output(json.dumps(PS_ITEMS[0]))) == 1
    assert cp.parse_ps_output("") == [] and cp.parse_ps_output("[]") == []
    assert cp.parse_ps_output("   \n ") == []


def test_parse_ps_garbage_raises():
    with pytest.raises(cp.ComposeError):
        cp.parse_ps_output("{không phải json}\n{cũng không}")


def test_service_status_health_states():
    unhealthy = cp.ServiceStatus("api", state="running", health="unhealthy")
    starting = cp.ServiceStatus("api", state="running", health="starting")
    failed = cp.ServiceStatus("s3-init", state="exited", exit_code=1)
    assert not unhealthy.ready and not starting.ready and not failed.completed


# ---------------------------------------------------------------- chạy lệnh
def test_run_builds_the_command_and_streams_both_pipes(make_runner):
    runner, popen = make_runner({"out": "dòng 1\nđòng 2\n", "err": "cảnh báo\n", "rc": 0})
    lines: list[str] = []
    res = runner.run(["config", "--quiet"], on_line=lines.append)
    proc = popen.made[0]
    assert proc.cmd[:4] == ["docker", "compose", "-f", str(runner.compose_file)]
    assert proc.cmd[4:] == ["config", "--quiet"]
    assert sorted(lines) == sorted(["dòng 1", "đòng 2", "cảnh báo"])
    assert res.ok and res.stdout == "dòng 1\nđòng 2" and res.stderr == "cảnh báo"
    assert proc.kwargs["cwd"] == str(runner.project_dir)
    assert proc.kwargs["env"]["COMPOSE_ANSI"] == "never" and proc.kwargs["env"]["PATH"] == "x"


def test_run_reports_failure_and_error_tail(make_runner):
    runner, _ = make_runner({"out": "", "err": "lỗi 1\nlỗi 2\n", "rc": 3})
    res = runner.run(["up"])
    assert not res.ok and res.returncode == 3
    assert res.error_tail() == "lỗi 1 | lỗi 2"


def test_callback_exceptions_do_not_break_the_run(make_runner):
    runner, _ = make_runner({"out": "a\nb\n", "rc": 0})

    def bad(line):
        raise RuntimeError("GUI hỏng")

    res = runner.run(["ps"], on_line=bad)
    assert res.ok and res.stdout == "a\nb"


def test_stdin_text_is_written_and_closed_but_not_put_in_argv(make_runner):
    runner, popen = make_runner({"rc": 0})
    runner.run(["exec", "-T", "api", "cat"], stdin_text="bi-mat-123\n")
    proc = popen.made[0]
    assert proc.stdin.data == "bi-mat-123\n" and proc.stdin.closed
    assert "bi-mat-123" not in " ".join(proc.cmd)


def test_without_stdin_text_stdin_is_devnull(make_runner):
    runner, popen = make_runner({"rc": 0})
    runner.run(["ps"])
    assert popen.made[0].stdin is None


def test_docker_missing_is_a_compose_error(repo):
    def popen(*a, **k):
        raise FileNotFoundError("docker")

    runner = cp.ComposeRunner(repo, popen=popen, base_env={})
    with pytest.raises(cp.ComposeError, match="docker"):
        runner.run(["ps"])


def test_other_os_errors_are_wrapped(repo):
    def popen(*a, **k):
        raise PermissionError(13, "Access is denied")

    runner = cp.ComposeRunner(repo, popen=popen, base_env={})
    with pytest.raises(cp.ComposeError, match="Access is denied"):
        runner.run(["ps"])


def test_captured_output_is_bounded(make_runner, monkeypatch):
    monkeypatch.setattr(cp, "_MAX_CAPTURED_LINES", 3)
    runner, _ = make_runner({"out": "".join(f"{i}\n" for i in range(10)), "rc": 0})
    assert runner.run(["logs"]).stdout == "7\n8\n9"


# ---------------------------------------------------------------- thao tác
def test_up_variants(make_runner):
    runner, popen = make_runner({})
    runner.up()
    runner.up(build=True, services=["api", "web"])
    runner.up(dask_workers=3)
    runner.up(dask_workers=3, services=["postgres"])  # không có dask-worker thì không scale
    runner.up(dask_workers=2, services=["dask-worker"])
    args = [p.cmd[4:] for p in popen.made]
    assert args[0] == ["up", "-d"]
    assert args[1] == ["up", "-d", "--build", "api", "web"]
    assert args[2] == ["up", "-d", "--scale", "dask-worker=3"]
    assert args[3] == ["up", "-d", "postgres"]
    assert args[4] == ["up", "-d", "--scale", "dask-worker=2", "dask-worker"]


def test_up_rejects_zero_workers(make_runner):
    runner, _ = make_runner({})
    with pytest.raises(ValueError):
        runner.up(dask_workers=0)


def test_stop_and_down(make_runner):
    runner, popen = make_runner({})
    runner.stop(["api", "airflow-scheduler"])
    runner.stop()
    runner.down()
    runner.down(remove_volumes=True)
    args = [p.cmd[4:] for p in popen.made]
    assert args == [
        ["stop", "api", "airflow-scheduler"],
        ["stop"],
        ["down", "--remove-orphans"],
        ["down", "--remove-orphans", "-v"],
    ]


def test_exec_cmd_uses_no_tty_and_passes_only_env_names(make_runner):
    runner, popen = make_runner({})
    runner.exec_cmd(
        "api", ["python", "-m", "co2.api", "has-users"], env={"PGPASSWORD": "tuyet-mat"}
    )
    proc = popen.made[0]
    assert proc.cmd[4:] == [
        "exec",
        "-T",
        "-e",
        "PGPASSWORD",
        "api",
        "python",
        "-m",
        "co2.api",
        "has-users",
    ]
    assert "tuyet-mat" not in " ".join(proc.cmd)
    assert proc.kwargs["env"]["PGPASSWORD"] == "tuyet-mat"


def test_run_once_args_name_volumes_and_no_deps(make_runner):
    runner, popen = make_runner({})
    runner.run_once("api", ["alembic", "upgrade", "head"], volumes=["D:/x:/backups", "D:/s:/s:ro"])
    cmd = popen.made[0].cmd[4:]
    assert cmd[:3] == ["run", "--rm", "-T"]
    name = cmd[cmd.index("--name") + 1]
    assert name.startswith("co2-desktop-")
    assert "--no-deps" in cmd
    assert cmd.count("-v") == 2 and "D:/x:/backups" in cmd and "D:/s:/s:ro" in cmd
    assert cmd[-4:] == ["api", "alembic", "upgrade", "head"]


def test_run_once_can_keep_dependencies_and_names_are_unique(make_runner):
    runner, popen = make_runner({})
    runner.run_once("api", ["true"], no_deps=False)
    runner.run_once("api", ["true"], no_deps=False)
    first, second = (p.cmd for p in popen.made)
    assert "--no-deps" not in first
    assert first[first.index("--name") + 1] != second[second.index("--name") + 1]


def test_ps_parses_output_and_raises_on_failure(make_runner):
    runner, popen = make_runner([{"out": json.dumps(PS_ITEMS)}, {"err": "boom", "rc": 1}])
    assert [s.service for s in runner.ps()] == ["postgres", "s3-init", "api"]
    assert popen.made[0].cmd[4:] == ["ps", "--all", "--format", "json"]
    with pytest.raises(cp.ComposeError, match="boom"):
        runner.ps(all_containers=False)
    assert popen.made[1].cmd[4:] == ["ps", "--format", "json"]


# ---------------------------------------------------------------- hủy
def test_cancel_terminates_the_running_process(make_runner):
    runner, popen = make_runner({"block": True})
    results: list[cp.CommandResult] = []
    t = threading.Thread(target=lambda: results.append(runner.run(["up", "-d"])))
    t.start()
    while not popen.made:
        pass
    runner.cancel()
    t.join(timeout=10)
    assert not t.is_alive()
    assert popen.made[0].terminated
    assert results[0].cancelled and not results[0].ok
    assert runner.cancelled


def test_commands_after_cancel_return_immediately_until_reset(make_runner):
    runner, popen = make_runner({})
    runner.cancel()
    res = runner.run(["ps"])
    assert res.cancelled and not res.ok and popen.made == []
    runner.reset_cancel()
    assert runner.run(["ps"]).ok and len(popen.made) == 1


def test_cancel_removes_the_orphan_run_container(make_runner, monkeypatch):
    removed: list[list[str]] = []
    done = threading.Event()

    def fake_run(cmd, **kwargs):
        removed.append(list(cmd))
        done.set()

    monkeypatch.setattr(cp.subprocess, "run", fake_run)
    runner, popen = make_runner({"block": True})
    t = threading.Thread(target=lambda: runner.run_once("api", ["sleep", "999"]))
    t.start()
    while not popen.made:
        pass
    name = popen.made[0].cmd[popen.made[0].cmd.index("--name") + 1]
    runner.cancel()
    t.join(timeout=10)
    assert done.wait(timeout=10)
    assert removed == [["docker", "rm", "-f", name]]


def test_cancel_without_a_running_process_is_harmless(make_runner):
    runner, _ = make_runner({})
    runner.cancel()
    runner.cancel()
    assert runner.cancelled


def test_timeout_terminates_the_process(make_runner):
    runner, popen = make_runner({"block": True})
    res = runner.run(["up"], timeout_s=0.05)
    assert res.timed_out and not res.ok and popen.made[0].terminated
    assert not res.cancelled


# ---------------------------------------------------------------- wait_for_services
def _states(runner, *snapshots):
    """Cho `runner.ps()` trả lần lượt các danh sách trạng thái (lần cuối lặp lại)."""
    queue = list(snapshots)
    runner.ps = lambda **kw: queue.pop(0) if len(queue) > 1 else queue[0]


def _svc(name, state="running", health="", exit_code=0):
    return cp.ServiceStatus(name, state=state, health=health, exit_code=exit_code)


def test_wait_for_services_succeeds_after_retries(make_runner):
    runner, _ = make_runner({})
    _states(
        runner,
        [_svc("postgres", health="starting")],
        [_svc("postgres", health="healthy"), _svc("s3-init", "exited", exit_code=0)],
    )
    res = runner.wait_for_services(running=["postgres"], completed=["s3-init"], timeout_s=60)
    assert res.ok and res.pending == ()


def test_wait_for_services_times_out_naming_what_is_pending(make_runner):
    runner, _ = make_runner({})
    clock = iter(range(0, 1000, 10))
    runner._clock = lambda: next(clock)
    _states(runner, [_svc("postgres", health="starting")])
    res = runner.wait_for_services(running=["postgres", "seaweedfs"], timeout_s=25)
    assert not res.ok and set(res.pending) == {"postgres", "seaweedfs"}
    assert "postgres" in res.detail


def test_wait_for_services_fails_fast_on_a_failed_oneshot(make_runner):
    runner, _ = make_runner({})
    _states(runner, [_svc("s3-init", "exited", exit_code=1)])
    res = runner.wait_for_services(completed=["s3-init"])
    assert not res.ok and "s3-init" in res.detail and "1" in res.detail


def test_wait_for_services_fails_fast_when_a_service_dies(make_runner):
    runner, _ = make_runner({})
    _states(runner, [_svc("postgres", "exited", exit_code=137)])
    res = runner.wait_for_services(running=["postgres"])
    assert not res.ok and "đã dừng" in res.detail


def test_wait_for_services_stops_when_cancelled(make_runner):
    runner, _ = make_runner({})
    _states(runner, [])
    runner.cancel()
    res = runner.wait_for_services(running=["postgres"])
    assert not res.ok and res.detail == "Đã hủy"


# ---------------------------------------------------------------- health
OK_BODY = json.dumps(
    {
        "status": "ok",
        "version": "0.1.0",
        "checks": {"postgres": {"status": "ok"}, "s3": {"status": "ok"}},
    }
)
DEGRADED_BODY = json.dumps(
    {
        "status": "degraded",
        "version": "0.1.0",
        "checks": {"postgres": {"status": "ok"}, "s3": {"status": "error", "detail": "timeout"}},
    }
)


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s


def _wait(fetch, clock=None, **kw):
    clock = clock or Clock()
    return cp.wait_for_api_health(
        "http://127.0.0.1:8000", fetch=fetch, sleep=clock.sleep, clock=clock, **kw
    ), clock


def test_health_url():
    assert cp.health_url("http://127.0.0.1:8000") == "http://127.0.0.1:8000/api/v1/health"
    assert cp.health_url("http://localhost:8081/") == "http://localhost:8081/api/v1/health"
    for bad in ("file:///etc/passwd", "127.0.0.1:8000", "ftp://x", ""):
        with pytest.raises(ValueError):
            cp.health_url(bad)


def test_evaluate_health():
    assert cp.evaluate_health(OK_BODY) == (True, "postgres=ok, s3=ok")
    ok, detail = cp.evaluate_health(DEGRADED_BODY)
    assert not ok and "s3=error" in detail
    assert not cp.evaluate_health("không phải json")[0]
    assert not cp.evaluate_health("[]")[0]
    assert not cp.evaluate_health('{"checks": {"postgres": {"status": "ok"}}}')[0]  # thiếu s3
    assert not cp.evaluate_health('{"checks": {"postgres": 1, "s3": 2}}')[0]


def test_health_ok_immediately():
    urls: list[str] = []

    def fetch(url, timeout):
        urls.append(url)
        return 200, OK_BODY

    res, clock = _wait(fetch)
    assert res.ok and res.attempts == 1 and clock.sleeps == []
    assert urls == ["http://127.0.0.1:8000/api/v1/health"]


def test_health_tolerates_transient_errors_while_stack_starts():
    script = iter(
        [
            ConnectionRefusedError(),
            urllib.error.HTTPError("u", 502, "Bad Gateway", {}, None),
            TimeoutError(),
            (200, "<html>nginx</html>"),
            (200, DEGRADED_BODY),
            (503, ""),
            (200, OK_BODY),
        ]
    )

    def fetch(url, timeout):
        item = next(script)
        if isinstance(item, Exception):
            raise item
        return item

    res, clock = _wait(fetch)
    assert res.ok and res.attempts == 7
    assert len(clock.sleeps) == 6


def test_health_times_out_with_the_last_reason():
    def fetch(url, timeout):
        return 200, DEGRADED_BODY

    res, clock = _wait(fetch, timeout_s=10, interval_s=2)
    assert not res.ok and "s3=error" in res.detail and "Quá 10s" in res.detail
    assert res.attempts >= 5 and clock.now >= 10


def test_health_timeout_when_never_reachable():
    def fetch(url, timeout):
        raise ConnectionRefusedError()

    res, _ = _wait(fetch, timeout_s=5)
    assert not res.ok and "ConnectionRefusedError" in res.detail


def test_health_can_be_cancelled():
    calls = []

    def fetch(url, timeout):
        calls.append(1)
        raise ConnectionRefusedError()

    res, _ = _wait(fetch, should_cancel=lambda: len(calls) >= 2)
    assert not res.ok and res.detail == "Đã hủy" and len(calls) == 2


def test_health_rejects_non_http_urls_before_any_request():
    def fetch(url, timeout):
        raise AssertionError("không được gọi")

    with pytest.raises(ValueError):
        cp.wait_for_api_health("file:///c:/secret", fetch=fetch)
