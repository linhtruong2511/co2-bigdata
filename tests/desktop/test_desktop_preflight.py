"""desktop.core.preflight: Docker, cổng TCP, dung lượng đĩa (mock subprocess/socket/shutil)."""

from __future__ import annotations

import socket
import subprocess
from types import SimpleNamespace

from desktop.core import preflight as pf


def _proc(stdout="", stderr="", rc=0):
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=rc)


def _runner(result=None, exc=None, seen=None):
    def run(args, **kwargs):
        if seen is not None:
            seen.append(args)
        if exc is not None:
            raise exc
        return result

    return run


# ---------------------------------------------------------------- docker
def test_docker_ok_reports_version():
    seen: list = []
    res = pf.check_docker(_runner(_proc("27.1.1|linux\n"), seen=seen))
    assert res.ok and res.code == pf.OK and res.version == "27.1.1"
    assert "27.1.1" in res.detail
    assert seen[0][:2] == ["docker", "info"]


def test_docker_not_installed():
    res = pf.check_docker(_runner(exc=FileNotFoundError("docker")))
    assert not res.ok and res.code == pf.DOCKER_NOT_INSTALLED
    assert "Docker Desktop" in res.detail


def test_docker_installed_but_not_running():
    res = pf.check_docker(_runner(_proc("", "failed to connect to the docker API\nmore", rc=1)))
    assert not res.ok and res.code == pf.DOCKER_NOT_RUNNING
    assert "failed to connect" in res.detail


def test_docker_empty_output_with_zero_exit_counts_as_not_running():
    res = pf.check_docker(_runner(_proc("", "", rc=0)))
    assert res.code == pf.DOCKER_NOT_RUNNING


def test_docker_timeout_means_not_ready():
    res = pf.check_docker(_runner(exc=subprocess.TimeoutExpired("docker", 5)), timeout_s=5)
    assert res.code == pf.DOCKER_NOT_RUNNING and "5" in res.detail


def test_docker_windows_containers_mode_is_rejected():
    res = pf.check_docker(_runner(_proc("27.1.1|windows\n")))
    assert not res.ok and res.code == pf.DOCKER_WRONG_ENGINE


def test_docker_other_os_error():
    res = pf.check_docker(_runner(exc=PermissionError(13, "Access is denied")))
    assert not res.ok and res.code == pf.CHECK_ERROR


# ---------------------------------------------------------------- compose
def test_compose_ok_strips_v_prefix():
    res = pf.check_compose(_runner(_proc("v2.29.1\n")))
    assert res.ok and res.version == "2.29.1"


def test_compose_missing_when_command_fails():
    res = pf.check_compose(_runner(_proc("", "docker: 'compose' is not a docker command", rc=1)))
    assert not res.ok and res.code == pf.COMPOSE_MISSING


def test_compose_without_docker_binary():
    res = pf.check_compose(_runner(exc=FileNotFoundError()))
    assert res.code == pf.DOCKER_NOT_INSTALLED


def test_compose_timeout():
    res = pf.check_compose(_runner(exc=subprocess.TimeoutExpired("docker", 1)))
    assert not res.ok and res.code == pf.CHECK_ERROR


# ---------------------------------------------------------------- cổng
def test_is_port_in_use_detects_a_real_listener():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        assert pf.is_port_in_use(port) is True
    assert pf.is_port_in_use(port) is False  # listener đã đóng


def test_is_port_in_use_is_fast_for_a_free_port():
    # Trên Windows `connect` tới cổng đóng có thể mất ~2 s; kiểm bằng bind thì tức thì
    import time

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    start = time.monotonic()
    assert pf.is_port_in_use(port) is False
    assert time.monotonic() - start < 0.5


def test_is_port_in_use_treats_unbindable_port_as_busy(monkeypatch):
    class Denied:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def setsockopt(self, *a):
            pass

        def bind(self, addr):
            raise PermissionError(13, "dải cổng bị Windows giữ chỗ")

    monkeypatch.setattr(pf.socket, "socket", lambda *a, **k: Denied())
    assert pf.is_port_in_use(9999) is True


def test_find_free_port_skips_busy_and_avoided():
    busy = {8001, 8002}
    got = pf.find_free_port(8000, avoid={8003}, in_use=lambda p: p in busy)
    assert got == 8004


def test_find_free_port_never_returns_the_start_port_and_stays_in_range():
    assert pf.find_free_port(8000, in_use=lambda p: False) == 8001
    assert pf.find_free_port(65535, in_use=lambda p: False) is None
    assert pf.find_free_port(8000, in_use=lambda p: True, max_tries=5) is None


def test_check_ports_all_free():
    ports = {"API_PORT": 8000, "WEB_PORT": 8081}
    result = pf.check_ports(ports, in_use=lambda p: False)
    assert [r.free for r in result] == [True, True]
    assert all(r.suggestion is None and r.reason == "" for r in result)


def test_check_ports_busy_port_gets_a_suggestion_that_avoids_other_ports():
    ports = {"API_PORT": 8000, "WEB_PORT": 8001}
    result = {r.name: r for r in pf.check_ports(ports, in_use=lambda p: p == 8000)}
    assert not result["API_PORT"].free
    assert "đang bị" in result["API_PORT"].reason
    assert result["API_PORT"].suggestion == 8002  # 8001 là cổng đã cấu hình cho WEB_PORT
    assert result["WEB_PORT"].free


def test_check_ports_flags_duplicate_configuration():
    ports = {"API_PORT": 8000, "WEB_PORT": 8000}
    result = pf.check_ports(ports, in_use=lambda p: False)
    assert result[0].free
    assert not result[1].free and "API_PORT" in result[1].reason
    assert result[1].suggestion == 8001


def test_check_ports_skip_ignores_ports_held_by_our_own_stack():
    called: list[int] = []

    def in_use(p):
        called.append(p)
        return True

    result = pf.check_ports({"API_PORT": 8000}, skip=["API_PORT"], in_use=in_use)
    assert result == [] and called == []


def test_check_ports_rejects_out_of_range():
    result = pf.check_ports({"API_PORT": 70000}, in_use=lambda p: False)
    assert not result[0].free and "1 đến 65535" in result[0].reason


def test_default_ports_cover_every_stack_variable():
    assert set(pf.PORT_VARIABLES) == {
        "POSTGRES_PORT",
        "S3_PORT",
        "SEAWEEDFS_PORT",
        "SEAWEEDFS_FILER_PORT",
        "AIRFLOW_PORT",
        "DASK_DASHBOARD_PORT",
        "API_PORT",
        "WEB_PORT",
    }
    assert len(set(pf.DEFAULT_PORTS.values())) == len(pf.DEFAULT_PORTS)


# ---------------------------------------------------------------- đĩa
GIB = 1024**3


def test_disk_space_ok(tmp_path):
    res = pf.check_disk_space(
        tmp_path, 10 * GIB, disk_usage=lambda p: (100 * GIB, 50 * GIB, 50 * GIB)
    )
    assert res.ok and res.free_bytes == 50 * GIB
    assert "50.0 GiB" in res.detail


def test_disk_space_not_enough(tmp_path):
    res = pf.check_disk_space(
        tmp_path, 10 * GIB, disk_usage=lambda p: (100 * GIB, 95 * GIB, 5 * GIB)
    )
    assert not res.ok and "không đủ" in res.detail


def test_disk_space_probes_nearest_existing_parent(tmp_path):
    seen: list[str] = []

    def usage(p):
        seen.append(p)
        return (10, 5, GIB)

    pf.check_disk_space(tmp_path / "chua" / "co" / "thu-muc", 1, disk_usage=usage)
    assert seen == [str(tmp_path)]


def test_disk_space_reports_os_error(tmp_path):
    def boom(p):
        raise OSError("hỏng")

    res = pf.check_disk_space(tmp_path, 1, disk_usage=boom)
    assert not res.ok and "hỏng" in res.detail


def test_disk_space_uses_real_disk_by_default(tmp_path):
    assert pf.check_disk_space(tmp_path, 1).ok
