"""Kiểm tra điều kiện trước khi cài: Docker, `docker compose`, cổng TCP trên 127.0.0.1, dung lượng ổ đĩa.

Mọi hàm trả kết quả có cấu trúc (không ném lỗi vì môi trường thiếu) để GUI hiển thị từng dòng đạt/không đạt.
Lệnh ngoài (`run`), kiểm cổng (`in_use`) và `disk_usage` đều truyền vào được để test không cần Docker thật.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from desktop.core._util import format_bytes, hidden_window_kwargs, tail_text

# Mã kết quả (`CheckResult.code`) để GUI chọn hướng dẫn phù hợp
OK = "ok"
DOCKER_NOT_INSTALLED = "docker_not_installed"
DOCKER_NOT_RUNNING = "docker_not_running"
DOCKER_WRONG_ENGINE = "docker_wrong_engine"  # Docker Desktop đang ở chế độ Windows containers
COMPOSE_MISSING = "compose_missing"
CHECK_ERROR = "error"

# Cổng publish ra máy host của stack. Compose KHÔNG có mặc định cho 4 cổng đầu (`${POSTGRES_PORT}:5432`...),
# nên ứng dụng luôn ghi đủ vào deploy/.env. Postgres dùng 5433 (như môi trường dev của dự án) để ít đụng
# Postgres cài sẵn trên máy ở 5432.
DEFAULT_PORTS: dict[str, int] = {
    "POSTGRES_PORT": 5433,
    "S3_PORT": 8333,
    "SEAWEEDFS_PORT": 9333,
    "SEAWEEDFS_FILER_PORT": 8888,
    "AIRFLOW_PORT": 8080,
    "DASK_DASHBOARD_PORT": 8787,
    "API_PORT": 8000,
    "WEB_PORT": 8081,
}
PORT_VARIABLES = tuple(DEFAULT_PORTS)

DEFAULT_MIN_FREE_BYTES = 20 * 1024**3  # image Docker (~vài GB) + dữ liệu ban đầu

_DOCKER_TIMEOUT_S = 20.0


@dataclass(frozen=True)
class CheckResult:
    """Kết quả một phép kiểm tra môi trường."""

    ok: bool
    detail: str
    code: str = OK
    version: str = ""


@dataclass(frozen=True)
class PortStatus:
    name: str
    port: int
    free: bool
    reason: str = ""
    suggestion: int | None = None  # cổng trống kế tiếp (chỉ có khi `free` là False và tìm được)


@dataclass(frozen=True)
class DiskCheck:
    ok: bool
    path: Path
    free_bytes: int
    required_bytes: int
    detail: str


Runner = Callable[..., subprocess.CompletedProcess]


def _run(run: Runner, args: list[str], timeout_s: float) -> subprocess.CompletedProcess:
    return run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        check=False,
        **hidden_window_kwargs(),
    )


def check_docker(run: Runner = subprocess.run, timeout_s: float = _DOCKER_TIMEOUT_S) -> CheckResult:
    """`docker info`: phân biệt chưa cài Docker, Docker Desktop chưa bật và chế độ Windows containers."""
    try:
        proc = _run(
            run, ["docker", "info", "--format", "{{.ServerVersion}}|{{.OSType}}"], timeout_s
        )
    except FileNotFoundError:
        return CheckResult(
            False,
            "Chưa cài Docker (không tìm thấy lệnh `docker`). Hãy cài Docker Desktop rồi chạy lại.",
            DOCKER_NOT_INSTALLED,
        )
    except subprocess.TimeoutExpired:
        return CheckResult(
            False,
            f"Docker không phản hồi sau {timeout_s:.0f} giây; Docker Desktop có thể đang khởi động.",
            DOCKER_NOT_RUNNING,
        )
    except OSError as exc:
        return CheckResult(False, f"Không chạy được `docker`: {exc.strerror or exc}", CHECK_ERROR)

    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or not out:
        reason = tail_text(proc.stderr or "", max_lines=2) or f"mã thoát {proc.returncode}"
        return CheckResult(
            False,
            f"Docker đã cài nhưng chưa chạy: hãy mở Docker Desktop và chờ nó sẵn sàng ({reason}).",
            DOCKER_NOT_RUNNING,
        )
    version, _, os_type = out.partition("|")
    if os_type.strip() and os_type.strip().lower() != "linux":
        return CheckResult(
            False,
            f"Docker đang ở chế độ {os_type.strip()} containers; cần chuyển sang Linux containers.",
            DOCKER_WRONG_ENGINE,
            version.strip(),
        )
    return CheckResult(True, f"Docker Engine {version.strip()}", OK, version.strip())


def check_compose(
    run: Runner = subprocess.run, timeout_s: float = _DOCKER_TIMEOUT_S
) -> CheckResult:
    """`docker compose version` (Compose v2 dạng plugin của Docker)."""
    try:
        proc = _run(run, ["docker", "compose", "version", "--short"], timeout_s)
    except FileNotFoundError:
        return CheckResult(
            False, "Chưa cài Docker (không tìm thấy lệnh `docker`).", DOCKER_NOT_INSTALLED
        )
    except subprocess.TimeoutExpired:
        return CheckResult(False, "`docker compose version` không phản hồi.", CHECK_ERROR)
    except OSError as exc:
        return CheckResult(
            False, f"Không chạy được `docker compose`: {exc.strerror or exc}", CHECK_ERROR
        )

    version = (proc.stdout or "").strip().lstrip("v")
    if proc.returncode != 0 or not version:
        return CheckResult(
            False,
            "Không có `docker compose` (Compose v2). Hãy cập nhật Docker Desktop.",
            COMPOSE_MISSING,
        )
    return CheckResult(True, f"Docker Compose {version}", OK, version)


def is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """Cổng `host:port` đã bị chiếm (hoặc không bind được) chưa.

    Kiểm bằng `bind` chứ không bằng `connect`: trên Windows, kết nối tới cổng loopback đang đóng có thể mất
    ~2 giây mới bị từ chối (nên `connect` + timeout báo nhầm cổng trống là bận). `bind` cũng bắt được listener
    ở `0.0.0.0` (Compose publish S3/SeaweedFS không gắn 127.0.0.1) và các dải cổng Windows giữ chỗ cho
    Hyper-V/WinNAT (bind bị `PermissionError`; Docker cũng không bind được ở đó).
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if hasattr(
            socket, "SO_EXCLUSIVEADDRUSE"
        ):  # Windows: SO_REUSEADDR cho phép chiếm cổng của tiến trình khác
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return True
    return False


def find_free_port(
    start: int,
    *,
    avoid: Collection[int] = (),
    in_use: Callable[[int], bool] = is_port_in_use,
    max_tries: int = 200,
) -> int | None:
    """Cổng trống đầu tiên **lớn hơn** `start`, bỏ qua các cổng trong `avoid`; `None` nếu không tìm được."""
    last = min(65535, start + max_tries)
    for candidate in range(max(start + 1, 1024), last + 1):
        if candidate not in avoid and not in_use(candidate):
            return candidate
    return None


def check_ports(
    ports: Mapping[str, int],
    *,
    skip: Iterable[str] = (),
    in_use: Callable[[int], bool] = is_port_in_use,
) -> list[PortStatus]:
    """Kiểm từng cổng cấu hình của stack; cổng bị chiếm (hoặc trùng cổng khác) kèm gợi ý cổng trống kế tiếp.

    `skip`: tên biến bỏ qua (ví dụ khi chính stack này đang chạy và đang giữ các cổng đó).
    """
    skipped = set(skip)
    taken = {
        p for p in ports.values() if isinstance(p, int)
    }  # cổng gợi ý không được trùng cổng đã cấu hình
    seen: dict[int, str] = {}
    out: list[PortStatus] = []
    for name, port in ports.items():
        if name in skipped:
            seen.setdefault(port, name)
            continue
        if not isinstance(port, int) or not 1 <= port <= 65535:
            out.append(PortStatus(name, port, False, "cổng phải từ 1 đến 65535"))
            continue
        reason = ""
        if port in seen:
            reason = f"trùng với {seen[port]}"
        else:
            seen[port] = name
            if in_use(port):
                reason = "đang bị chương trình khác dùng"
        if not reason:
            out.append(PortStatus(name, port, True))
            continue
        suggestion = find_free_port(port, avoid=taken, in_use=in_use)
        if suggestion is not None:
            taken.add(suggestion)
        out.append(PortStatus(name, port, False, reason, suggestion))
    return out


def check_disk_space(
    path: Path | str,
    required_bytes: int = DEFAULT_MIN_FREE_BYTES,
    *,
    disk_usage: Callable[[str], tuple[int, int, int]] = shutil.disk_usage,
) -> DiskCheck:
    """Dung lượng trống của ổ chứa `path` (đi lên thư mục cha gần nhất đang tồn tại nếu `path` chưa có)."""
    target = Path(path)
    probe = target
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free = int(disk_usage(str(probe))[2])
    except OSError as exc:
        return DiskCheck(
            False, target, 0, required_bytes, f"Không đọc được dung lượng ổ đĩa: {exc}"
        )
    ok = free >= required_bytes
    detail = f"Trống {format_bytes(free)}, cần tối thiểu {format_bytes(required_bytes)} tại {probe}"
    if not ok:
        detail += " — không đủ chỗ"
    return DiskCheck(ok, target, free, required_bytes, detail)
