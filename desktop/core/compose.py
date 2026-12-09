"""Bao bọc `docker compose -f deploy/docker-compose.yml ...` cho ứng dụng Desktop.

* Tìm `docker-compose.yml` theo `repo_root` truyền vào (và các vị trí dự phòng khi chạy từ exe PyInstaller).
* Stdout/stderr được đọc từng dòng, đẩy qua callback `on_line` và gom lại trong `CommandResult`.
* Hủy an toàn: `ComposeRunner.cancel()` dừng tiến trình đang chạy (terminate rồi kill) và, với `run_once`,
  gỡ container `compose run` đặt tên riêng để không để lại container mồ côi.
* Mật khẩu/secret **không bao giờ** đi qua argv: dùng `stdin_text` hoặc `env` (chỉ truyền tên biến `-e NAME`).
"""

from __future__ import annotations

import collections
import http.client
import json
import logging
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlparse

from desktop.core._util import hidden_window_kwargs, tail_text

log = logging.getLogger(__name__)

COMPOSE_RELATIVE = Path("deploy") / "docker-compose.yml"
# Giữ tối đa chừng này dòng mỗi luồng trong `CommandResult` (log dài của `up --build` không làm phình bộ nhớ)
_MAX_CAPTURED_LINES = 5000
_KILL_GRACE_S = 8.0

LineCallback = Callable[[str], None]


class ComposeError(RuntimeError):
    """Lỗi chạy `docker compose` (không tìm thấy tệp, lệnh thất bại, đầu ra không đọc được)."""


class ComposeNotFound(ComposeError):
    """Không tìm thấy `deploy/docker-compose.yml`."""


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""
    cancelled: bool = False
    timed_out: bool = False
    command: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.cancelled and not self.timed_out

    def error_tail(self) -> str:
        """Vài dòng cuối của stderr (hoặc stdout) cho thông báo lỗi."""
        return tail_text(self.stderr) or tail_text(self.stdout)


@dataclass(frozen=True)
class ServiceStatus:
    """Một dòng của `docker compose ps --all --format json`."""

    service: str
    name: str = ""
    state: str = ""  # running | exited | restarting | created | paused | dead
    health: str = ""  # healthy | unhealthy | starting | "" (không có healthcheck)
    exit_code: int = 0
    status: str = ""

    @property
    def running(self) -> bool:
        return self.state == "running"

    @property
    def ready(self) -> bool:
        """Đang chạy và (nếu có healthcheck) đã healthy."""
        return self.running and self.health in ("", "healthy")

    @property
    def completed(self) -> bool:
        """Dịch vụ chạy một lần đã kết thúc thành công (ví dụ `s3-init`)."""
        return self.state == "exited" and self.exit_code == 0


@dataclass(frozen=True)
class WaitResult:
    ok: bool
    detail: str
    pending: tuple[str, ...] = ()


@dataclass(frozen=True)
class HealthStatus:
    ok: bool
    detail: str
    attempts: int = 0
    elapsed_s: float = 0.0


# ---------------------------------------------------------------- tìm compose file
def candidate_compose_paths(repo_root: Path | str | None = None) -> list[Path]:
    """Các vị trí có thể chứa `docker-compose.yml`, theo thứ tự ưu tiên.

    Gồm `<repo_root>/deploy/`, `<repo_root>/` rồi (khi chạy từ exe PyInstaller) thư mục giải nén `_MEIPASS`
    và thư mục chứa exe, mỗi nơi tìm `deploy/docker-compose.yml` hoặc `docker-compose.yml`.
    """
    roots: list[Path] = []
    if repo_root is not None:
        roots.append(Path(repo_root))
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
        roots.append(Path(sys.executable).parent)
    out: list[Path] = []
    for root in roots:
        for p in (root / COMPOSE_RELATIVE, root / "docker-compose.yml"):
            if p not in out:
                out.append(p)
    return out


def find_compose_file(repo_root: Path | str | None = None) -> Path:
    """Đường dẫn tuyệt đối tới compose file đầu tiên tồn tại; `ComposeNotFound` nếu không có."""
    candidates = candidate_compose_paths(repo_root)
    for p in candidates:
        if p.is_file():
            return p.resolve()
    tried = ", ".join(str(p) for p in candidates) or "(không có thư mục gốc nào)"
    raise ComposeNotFound(f"Không tìm thấy docker-compose.yml (đã thử: {tried})")


# ---------------------------------------------------------------- phân tích `ps`
def parse_ps_output(text: str) -> list[ServiceStatus]:
    """Đọc đầu ra `docker compose ps --format json`: mảng JSON (Compose cũ) hoặc mỗi dòng một đối tượng (mới)."""
    text = text.strip()
    if not text:
        return []
    objects: list[Any]
    try:
        data = json.loads(text)
        objects = data if isinstance(data, list) else [data]
    except ValueError:
        objects = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                objects.append(json.loads(line))
            except ValueError as exc:
                raise ComposeError("Không đọc được đầu ra của `docker compose ps`") from exc
    out = []
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        service = obj.get("Service") or obj.get("Name") or ""
        try:
            exit_code = int(obj.get("ExitCode") or 0)
        except (TypeError, ValueError):
            exit_code = 0
        out.append(
            ServiceStatus(
                service=str(service),
                name=str(obj.get("Name") or ""),
                state=str(obj.get("State") or "").lower(),
                health=str(obj.get("Health") or "").lower(),
                exit_code=exit_code,
                status=str(obj.get("Status") or ""),
            )
        )
    return out


# ---------------------------------------------------------------- runner
class ComposeRunner:
    """Chạy lệnh `docker compose` cho stack của dự án.

    `popen` và `sleep`/`clock` truyền vào được để test không cần Docker. Một runner dùng cho một công việc
    tại một thời điểm; gọi `cancel()` từ luồng khác để hủy (và `reset_cancel()` trước công việc mới).
    """

    def __init__(
        self,
        repo_root: Path | str | None = None,
        *,
        compose_file: Path | str | None = None,
        docker_bin: str = "docker",
        base_env: Mapping[str, str] | None = None,
        popen: Callable[..., Any] = subprocess.Popen,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.repo_root = Path(repo_root) if repo_root is not None else None
        self.compose_file = Path(compose_file) if compose_file else find_compose_file(repo_root)
        if not self.compose_file.is_file():
            raise ComposeNotFound(f"Không tìm thấy {self.compose_file}")
        self.docker_bin = docker_bin
        self._base_env = dict(os.environ if base_env is None else base_env)
        self._popen = popen
        self._sleep = sleep
        self._clock = clock
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._proc: Any = None
        self._container: str | None = None

    # --- thông tin
    @property
    def project_dir(self) -> Path:
        """Thư mục chứa compose file (nơi Compose đọc `.env`)."""
        return self.compose_file.parent

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def base_command(self) -> list[str]:
        return [self.docker_bin, "compose", "-f", str(self.compose_file)]

    # --- hủy
    def cancel(self) -> None:
        """Yêu cầu hủy: tiến trình đang chạy bị dừng, các lệnh sau trả `cancelled` ngay (đến khi `reset_cancel`)."""
        self._cancel.set()
        with self._lock:
            proc, container = self._proc, self._container
        if proc is not None:
            self._terminate(proc)
        if container:
            # `docker rm -f` có thể mất vài giây: không chặn luồng gọi (thường là luồng GUI)
            threading.Thread(target=self._remove_container, args=(container,), daemon=True).start()

    def reset_cancel(self) -> None:
        self._cancel.clear()

    def _terminate(self, proc: Any) -> None:
        try:
            if proc.poll() is None:
                proc.terminate()
                timer = threading.Timer(_KILL_GRACE_S, self._kill_if_alive, args=(proc,))
                timer.daemon = True
                timer.start()
        except OSError:
            log.debug("không dừng được tiến trình docker", exc_info=True)

    @staticmethod
    def _kill_if_alive(proc: Any) -> None:
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            log.debug("không kill được tiến trình docker", exc_info=True)

    def _remove_container(self, name: str) -> None:
        """Gỡ container `compose run` bị bỏ lại sau khi hủy (best effort)."""
        try:
            subprocess.run(
                [self.docker_bin, "rm", "-f", name],
                capture_output=True,
                check=False,
                timeout=30,
                **hidden_window_kwargs(),
            )
        except (OSError, subprocess.SubprocessError):
            log.debug("không gỡ được container %s", name, exc_info=True)

    # --- chạy lệnh
    def run(
        self,
        args: Sequence[str],
        *,
        stdin_text: str | None = None,
        on_line: LineCallback | None = None,
        env: Mapping[str, str] | None = None,
        timeout_s: float | None = None,
        container: str | None = None,
    ) -> CommandResult:
        """Chạy `docker compose -f <file> <args>` và chờ xong.

        `stdin_text` được ghi vào stdin rồi đóng (dùng cho mật khẩu). `env` bổ sung vào môi trường của tiến trình
        (không vào argv). `container`: tên container cần gỡ nếu bị hủy (xem `run_once`).
        """
        cmd = [*self.base_command(), *args]
        if self._cancel.is_set():
            return CommandResult(-1, cancelled=True, command=tuple(cmd))
        run_env = {**self._base_env, "COMPOSE_ANSI": "never", "COMPOSE_PROGRESS": "plain"}
        run_env.update(env or {})
        try:
            proc = self._popen(
                cmd,
                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(self.project_dir),
                env=run_env,
                **hidden_window_kwargs(),
            )
        except FileNotFoundError as exc:
            raise ComposeError("Không tìm thấy lệnh `docker` (chưa cài Docker?)") from exc
        except OSError as exc:
            raise ComposeError(f"Không chạy được docker: {exc.strerror or exc}") from exc

        with self._lock:
            self._proc, self._container = proc, container
        out_lines: collections.deque[str] = collections.deque(maxlen=_MAX_CAPTURED_LINES)
        err_lines: collections.deque[str] = collections.deque(maxlen=_MAX_CAPTURED_LINES)
        emit_lock = threading.Lock()

        def pump(stream: IO[str] | None, sink: collections.deque[str]) -> None:
            if stream is None:
                return
            for raw in stream:
                line = raw.rstrip("\r\n")
                sink.append(line)
                if on_line is not None:
                    with emit_lock:
                        try:
                            on_line(line)
                        except Exception:
                            log.debug("callback on_line lỗi", exc_info=True)

        threads = [
            threading.Thread(target=pump, args=(proc.stdout, out_lines), daemon=True),
            threading.Thread(target=pump, args=(proc.stderr, err_lines), daemon=True),
        ]
        for t in threads:
            t.start()

        timed_out = threading.Event()
        timer: threading.Timer | None = None
        if timeout_s is not None:

            def on_timeout() -> None:
                timed_out.set()
                self._terminate(proc)

            timer = threading.Timer(timeout_s, on_timeout)
            timer.daemon = True
            timer.start()
        try:
            if stdin_text is not None and proc.stdin is not None:
                try:
                    proc.stdin.write(stdin_text)
                    proc.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass  # tiến trình đã thoát sớm; mã thoát sẽ báo lỗi
                finally:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
            returncode = proc.wait()
            for t in threads:
                t.join(timeout=5)
        finally:
            if timer is not None:
                timer.cancel()
            with self._lock:
                self._proc = self._container = None
        return CommandResult(
            returncode=returncode,
            stdout="\n".join(out_lines),
            stderr="\n".join(err_lines),
            cancelled=self._cancel.is_set(),
            timed_out=timed_out.is_set(),
            command=tuple(cmd),
        )

    # --- thao tác
    def ps(self, *, all_containers: bool = True) -> list[ServiceStatus]:
        """Trạng thái các container của stack (`ps --all --format json`)."""
        args = ["ps", "--format", "json"]
        if all_containers:
            args.insert(1, "--all")
        res = self.run(args)
        if res.cancelled:
            return []
        if not res.ok:
            raise ComposeError(
                f"`docker compose ps` thất bại (mã {res.returncode}): {res.error_tail()}"
            )
        return parse_ps_output(res.stdout)

    def up(
        self,
        *,
        build: bool = False,
        services: Sequence[str] | None = None,
        dask_workers: int = 1,
        on_line: LineCallback | None = None,
    ) -> CommandResult:
        """`up -d [--build] [--scale dask-worker=N] [dịch vụ...]`."""
        if dask_workers < 1:
            raise ValueError("dask_workers phải >= 1")
        args = ["up", "-d"]
        if build:
            args.append("--build")
        if dask_workers != 1 and (not services or "dask-worker" in services):
            args += ["--scale", f"dask-worker={dask_workers}"]
        args += list(services or [])
        return self.run(args, on_line=on_line)

    def stop(
        self, services: Sequence[str] | None = None, *, on_line: LineCallback | None = None
    ) -> CommandResult:
        return self.run(["stop", *(services or [])], on_line=on_line)

    def down(
        self, *, remove_volumes: bool = False, on_line: LineCallback | None = None
    ) -> CommandResult:
        """`down --remove-orphans [-v]`. `remove_volumes=True` **xóa dữ liệu** (Postgres, SeaweedFS...)."""
        args = ["down", "--remove-orphans"]
        if remove_volumes:
            args.append("-v")
        return self.run(args, on_line=on_line)

    @staticmethod
    def _env_args(env: Mapping[str, str] | None) -> list[str]:
        args: list[str] = []
        for name in env or {}:
            args += [
                "-e",
                name,
            ]  # chỉ tên biến: giá trị đi qua môi trường tiến trình, không lộ trong argv
        return args

    def exec_cmd(
        self,
        service: str,
        command: Sequence[str],
        *,
        stdin_text: str | None = None,
        env: Mapping[str, str] | None = None,
        on_line: LineCallback | None = None,
        timeout_s: float | None = None,
    ) -> CommandResult:
        """`exec -T <dịch vụ> <lệnh...>` trong container đang chạy."""
        args = ["exec", "-T", *self._env_args(env), service, *command]
        return self.run(args, stdin_text=stdin_text, env=env, on_line=on_line, timeout_s=timeout_s)

    def run_once(
        self,
        service: str,
        command: Sequence[str],
        *,
        volumes: Iterable[str] = (),
        env: Mapping[str, str] | None = None,
        no_deps: bool = True,
        stdin_text: str | None = None,
        on_line: LineCallback | None = None,
        timeout_s: float | None = None,
    ) -> CommandResult:
        """`run --rm -T [--no-deps] [-v ...] <dịch vụ> <lệnh...>` trong container tạm mới.

        Container được đặt tên riêng để `cancel()` gỡ được (kill client `docker` không dừng container).
        """
        name = f"co2-desktop-{secrets.token_hex(4)}"
        args = ["run", "--rm", "-T", "--name", name]
        if no_deps:
            args.append("--no-deps")
        for v in volumes:
            args += ["-v", v]
        args += [*self._env_args(env), service, *command]
        return self.run(
            args,
            stdin_text=stdin_text,
            env=env,
            on_line=on_line,
            timeout_s=timeout_s,
            container=name,
        )

    def wait_for_services(
        self,
        *,
        running: Sequence[str] = (),
        completed: Sequence[str] = (),
        timeout_s: float = 180.0,
        interval_s: float = 3.0,
    ) -> WaitResult:
        """Chờ các dịch vụ `running` đạt trạng thái sẵn sàng (healthy nếu có healthcheck) và các dịch vụ
        một lần `completed` thoát mã 0. Dừng sớm nếu dịch vụ một lần thoát lỗi hoặc dịch vụ chạy lâu bị chết."""
        deadline = self._clock() + timeout_s
        pending: tuple[str, ...] = ()
        while True:
            if self._cancel.is_set():
                return WaitResult(False, "Đã hủy", pending)
            by_service = {s.service: s for s in self.ps()}
            pending_list: list[str] = []
            for name in running:
                s = by_service.get(name)
                if s is not None and s.state in ("exited", "dead"):
                    return WaitResult(False, f"Dịch vụ {name} đã dừng (mã {s.exit_code})", (name,))
                if s is None or not s.ready:
                    pending_list.append(name)
            for name in completed:
                s = by_service.get(name)
                if s is not None and s.state in ("exited", "dead") and s.exit_code != 0:
                    return WaitResult(
                        False, f"Dịch vụ {name} thoát lỗi (mã {s.exit_code})", (name,)
                    )
                if s is None or not s.completed:
                    pending_list.append(name)
            pending = tuple(pending_list)
            if not pending:
                return WaitResult(True, "Các dịch vụ đã sẵn sàng")
            if self._clock() >= deadline:
                return WaitResult(
                    False, f"Quá {timeout_s:.0f}s mà chưa sẵn sàng: {', '.join(pending)}", pending
                )
            self._sleep(interval_s)


# ---------------------------------------------------------------- health API
def health_url(base_url: str) -> str:
    """`http://127.0.0.1:8000` -> `http://127.0.0.1:8000/api/v1/health` (chỉ nhận http/https)."""
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"URL API không hợp lệ: {base_url!r}")
    return base_url.rstrip("/") + "/api/v1/health"


def _http_get(url: str, timeout_s: float) -> tuple[int, str]:
    # Scheme đã được `health_url` giới hạn ở http/https
    with urllib.request.urlopen(url, timeout=timeout_s) as resp:
        return resp.status, resp.read(1 << 20).decode("utf-8", errors="replace")


def evaluate_health(body: str) -> tuple[bool, str]:
    """`/health` đạt khi cả `checks.postgres` và `checks.s3` đều `ok` (API còn trả 200 khi `degraded`)."""
    try:
        data = json.loads(body)
    except ValueError:
        return False, "phản hồi /health không đúng định dạng"
    checks = data.get("checks") if isinstance(data, dict) else None
    if not isinstance(checks, dict):
        return False, "phản hồi /health không đúng định dạng"
    parts = []
    ok = True
    for name in ("postgres", "s3"):
        item = checks.get(name)
        status = item.get("status") if isinstance(item, dict) else None
        parts.append(f"{name}={status or 'không rõ'}")
        ok = ok and status == "ok"
    return ok, ", ".join(parts)


def wait_for_api_health(
    base_url: str,
    timeout_s: float = 120.0,
    *,
    interval_s: float = 2.0,
    request_timeout_s: float = 5.0,
    fetch: Callable[[str, float], tuple[int, str]] = _http_get,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    should_cancel: Callable[[], bool] | None = None,
) -> HealthStatus:
    """Poll `GET <base_url>/api/v1/health` tới khi `postgres` và `s3` đều `ok` hoặc hết `timeout_s`.

    Chịu lỗi tạm thời lúc stack vừa khởi động (từ chối kết nối, 502/503 từ nginx, quá hạn, JSON dở dang).
    """
    url = health_url(base_url)
    start = clock()
    attempts = 0
    last = "chưa có phản hồi"
    while True:
        if should_cancel is not None and should_cancel():
            return HealthStatus(False, "Đã hủy", attempts, clock() - start)
        attempts += 1
        try:
            status, body = fetch(url, request_timeout_s)
            if status == 200:
                ok, last = evaluate_health(body)
                if ok:
                    return HealthStatus(True, last, attempts, clock() - start)
            else:
                last = f"HTTP {status}"
        except urllib.error.HTTPError as exc:
            last = f"HTTP {exc.code}"
        except (OSError, http.client.HTTPException, ValueError) as exc:
            last = f"chưa kết nối được ({type(exc).__name__})"
        if clock() - start >= timeout_s:
            return HealthStatus(False, f"Quá {timeout_s:.0f}s: {last}", attempts, clock() - start)
        sleep(interval_s)
