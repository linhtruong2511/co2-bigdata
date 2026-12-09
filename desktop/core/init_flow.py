"""Hai luồng khởi tạo hệ thống, sạch và chạy lại được (idempotent):

  * `restore_from_backup`: dựng hạ tầng -> khôi phục CSDL/bucket từ thư mục backup -> bật đủ stack -> chờ health.
  * `init_fresh`: bật đủ stack -> `alembic upgrade head` -> (tùy chọn) nạp dữ liệu trạm -> chờ health.

Mọi thao tác đi qua `ComposeRunner` (lệnh `docker compose`); hàm trả `InitResult` thay vì ném lỗi để GUI hiển
thị từng bước. Hủy giữa chừng: `runner.cancel()`, luồng dừng ở bước hiện tại và trả `cancelled=True`.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from desktop.core import backup_inspect, env_config
from desktop.core.compose import CommandResult, HealthStatus, wait_for_api_health

if TYPE_CHECKING:
    from desktop.core.compose import ComposeRunner

STEP_START = "start"
STEP_OK = "ok"
STEP_SKIP = "skip"
STEP_ERROR = "error"

API_SERVICE = "api"
INFRA_SERVICES = ("postgres", "seaweedfs", "s3-init")
RESTORE_DB_ORDER = ("co2", "airflow", "mlflow")  # co2 trước: là CSDL nghiệp vụ chính
DEFAULT_API_URL = "http://127.0.0.1:8000"
# Thư mục backup nguồn khác `BACKUP_HOST_DIR` được gắn vào đây (không đè /backups của service `api`, tránh
# trùng điểm gắn) và chỉ cho `co2.backup` qua `--dir`.
SOURCE_MOUNT = "/backup-source"
STATIONS_MOUNT = "/tmp/stations"

StepCallback = Callable[["StepEvent"], None]
HealthWaiter = Callable[..., HealthStatus]


@dataclass(frozen=True)
class StepEvent:
    step: str
    status: str  # STEP_START | STEP_OK | STEP_SKIP | STEP_ERROR
    detail: str = ""


@dataclass
class InitResult:
    ok: bool = False
    cancelled: bool = False
    error: str | None = None
    failed_step: str | None = None
    steps: list[StepEvent] = field(default_factory=list)  # chỉ các sự kiện kết thúc (ok/skip/error)
    warnings: list[str] = field(default_factory=list)


class FlowError(Exception):
    """Một bước của luồng khởi tạo thất bại (thông báo tiếng Việt, không chứa secret)."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(message)
        self.step = step


class FlowCancelled(FlowError):
    def __init__(self, step: str) -> None:
        super().__init__(step, "Đã hủy")


@dataclass(frozen=True)
class RestoreOptions:
    backup_dir: Path
    snapshot_id: str | None = None  # None: snapshot mới nhất có đủ các CSDL được chọn
    databases: tuple[str, ...] = ("co2",)
    buckets: tuple[str, ...] = ("processed",)
    overwrite_files: bool = False
    api_base_url: str = DEFAULT_API_URL
    wait_timeout_s: float = 180.0
    health_timeout_s: float = 180.0
    # Thư mục `BACKUP_HOST_DIR` hiệu lực; None thì suy ra từ deploy/.env (mặc định `<repo>/backups`)
    host_backup_dir: Path | None = None


@dataclass(frozen=True)
class FreshOptions:
    include_stations: bool = False
    stations_dir: Path | None = None  # mặc định `<repo_root>/stations`
    build: bool = False
    dask_workers: int = 1
    api_base_url: str = DEFAULT_API_URL
    health_timeout_s: float = 180.0


# ---------------------------------------------------------------- khung chạy bước
class _Flow:
    def __init__(self, runner: ComposeRunner, on_step: StepCallback | None) -> None:
        self.runner = runner
        self._on_step = on_step
        self.result = InitResult()

    def _emit(self, step: str, status: str, detail: str = "", *, final: bool = True) -> None:
        event = StepEvent(step, status, detail)
        if final:
            self.result.steps.append(event)
        if self._on_step is not None:
            self._on_step(event)

    def begin(self, step: str, detail: str = "") -> None:
        if self.runner.cancelled:
            raise FlowCancelled(step)
        self._emit(step, STEP_START, detail, final=False)

    def done(self, step: str, detail: str = "") -> None:
        self._emit(step, STEP_OK, detail)

    def skip(self, step: str, detail: str) -> None:
        self._emit(step, STEP_SKIP, detail)

    def warn(self, message: str) -> None:
        self.result.warnings.append(message)

    def check(self, step: str, res: CommandResult, what: str) -> CommandResult:
        if res.cancelled:
            raise FlowCancelled(step)
        if not res.ok:
            reason = "quá thời gian" if res.timed_out else f"mã thoát {res.returncode}"
            tail = res.error_tail()
            raise FlowError(step, f"{what} thất bại ({reason})" + (f": {tail}" if tail else ""))
        return res

    def wait_health(self, step: str, waiter: HealthWaiter, url: str, timeout_s: float) -> None:
        self.begin(step, "Chờ API sẵn sàng (Postgres và S3 báo ok)")
        status = waiter(url, timeout_s, should_cancel=lambda: self.runner.cancelled)
        if self.runner.cancelled:
            raise FlowCancelled(step)
        if not status.ok:
            raise FlowError(step, f"API chưa sẵn sàng: {status.detail}")
        self.done(step, status.detail)

    def finish(self, body: Callable[[], None]) -> InitResult:
        """Chạy `body` (ném `FlowError`/`FlowCancelled` khi hỏng) và gói kết quả."""
        self.runner.reset_cancel()
        try:
            body()
            self.result.ok = True
        except FlowCancelled as exc:
            self.result.cancelled = True
            self.result.failed_step = exc.step
            self.result.error = "Đã hủy"
            self._emit(exc.step, STEP_ERROR, "Đã hủy")
        except FlowError as exc:
            self.result.failed_step = exc.step
            self.result.error = str(exc)
            self._emit(exc.step, STEP_ERROR, str(exc))
        return self.result


# ---------------------------------------------------------------- restore từ backup
def effective_backup_host_dir(runner: ComposeRunner) -> Path:
    """`BACKUP_HOST_DIR` mà Compose dùng cho service `api` (mặc định `<thư mục compose>/../backups`)."""
    root = runner.repo_root if runner.repo_root is not None else runner.project_dir.parent
    configured = env_config.read_deploy_env(root).get("BACKUP_HOST_DIR", "").strip()
    base = Path(configured) if configured else Path("..") / "backups"
    return base if base.is_absolute() else runner.project_dir / base


def _same_dir(a: Path, b: Path) -> bool:
    def norm(p: Path) -> str:
        return os.path.normcase(os.path.abspath(p))

    return norm(a) == norm(b)


def _docker_path(path: Path) -> str:
    """Đường dẫn host cho `-v` (`D:/a/b`: dấu `/` tránh nhầm `\\` là ký tự thoát)."""
    return Path(path).resolve().as_posix()


def plan_restore(
    scan: backup_inspect.BackupScan, opts: RestoreOptions
) -> backup_inspect.DbSnapshot | None:
    """Kiểm tra lựa chọn rồi trả snapshot sẽ dùng (None nếu không chọn CSDL nào). Ném `FlowError("kiểm tra")`."""
    step = "kiểm tra"
    if not scan.exists:
        raise FlowError(step, f"Thư mục backup không tồn tại: {opts.backup_dir}")
    if not opts.databases and not opts.buckets:
        raise FlowError(step, "Chưa chọn CSDL hay bucket nào để khôi phục")
    unknown_db = [d for d in opts.databases if d not in RESTORE_DB_ORDER]
    if unknown_db:
        raise FlowError(step, f"CSDL không được hỗ trợ: {', '.join(unknown_db)}")
    for bucket in opts.buckets:
        if bucket not in scan.selectable_buckets:
            raise FlowError(step, f"Bucket {bucket!r} không có dữ liệu trong gương backup")
    if not opts.databases:
        return None
    if opts.snapshot_id is not None:
        snap = scan.snapshot(opts.snapshot_id)
        if snap is None:
            raise FlowError(step, f"Không có snapshot {opts.snapshot_id}")
    else:
        snap = scan.latest_snapshot_with(opts.databases)
        if snap is None:
            raise FlowError(
                step, f"Không có snapshot nào chứa đủ CSDL: {', '.join(opts.databases)}"
            )
    missing = [d for d in opts.databases if d not in snap.restorable_databases]
    if missing:
        raise FlowError(
            step, f"Snapshot {snap.id} thiếu hoặc hỏng tệp dump của: {', '.join(missing)}"
        )
    return snap


def restore_from_backup(
    runner: ComposeRunner,
    opts: RestoreOptions,
    *,
    on_step: StepCallback | None = None,
    on_line: Callable[[str], None] | None = None,
    scan: backup_inspect.BackupScan | None = None,
    health_waiter: HealthWaiter = wait_for_api_health,
) -> InitResult:
    """Khôi phục hệ thống từ thư mục backup (xem docstring module)."""
    flow = _Flow(runner, on_step)

    def body() -> None:
        flow.begin("kiểm tra", "Đọc thư mục backup")
        snapshot = plan_restore(scan or backup_inspect.scan_backup_dir(opts.backup_dir), opts)
        flow.done("kiểm tra", f"Snapshot {snapshot.id}" if snapshot else "Chỉ khôi phục tệp S3")

        flow.begin("hạ tầng", "Khởi động Postgres, SeaweedFS và tạo bucket")
        flow.check(
            "hạ tầng", runner.up(services=INFRA_SERVICES, on_line=on_line), "Khởi động hạ tầng"
        )
        waited = runner.wait_for_services(
            running=("postgres", "seaweedfs"), completed=("s3-init",), timeout_s=opts.wait_timeout_s
        )
        if runner.cancelled:
            raise FlowCancelled("hạ tầng")
        if not waited.ok:
            raise FlowError("hạ tầng", waited.detail)
        flow.done("hạ tầng", waited.detail)

        mount_args, dir_args = _backup_source_args(runner, opts)
        # `--dir` đi sau tên nhóm lệnh của co2.backup: `python -m co2.backup --dir X db restore ...`
        base = ["python", "-m", "co2.backup", *dir_args]

        databases = [d for d in RESTORE_DB_ORDER if d in opts.databases]
        if databases:
            _stop_blocking_services(flow, databases, on_line)
            assert snapshot is not None
            for db in databases:
                step = f"khôi phục CSDL {db}"
                flow.begin(step, f"Snapshot {snapshot.id} -> {db} (thay thế CSDL hiện có)")
                cmd = [*base, "db", "restore", "--snapshot", snapshot.id, "--database", db]
                cmd += ["--target", db, "--replace", "--yes"]
                flow.check(
                    step,
                    runner.run_once(API_SERVICE, cmd, volumes=mount_args, on_line=on_line),
                    f"Khôi phục CSDL {db}",
                )
                flow.done(step)
            if "airflow" in databases:
                flow.warn(
                    "Đã khôi phục CSDL airflow: AIRFLOW_FERNET_KEY trong deploy/.env phải là khóa đã dùng "
                    "lúc backup, nếu không các connection/variable mã hóa sẽ không đọc được."
                )

        if opts.buckets:
            step = "khôi phục tệp S3"
            flow.begin(step, f"Bucket: {', '.join(opts.buckets)}")
            cmd = [*base, "files", "restore"]
            for bucket in opts.buckets:
                cmd += ["--bucket", bucket]
            if opts.overwrite_files:
                cmd.append("--overwrite")
            cmd.append("--yes")
            flow.check(
                step,
                runner.run_once(API_SERVICE, cmd, volumes=mount_args, on_line=on_line),
                "Khôi phục tệp S3",
            )
            flow.done(step)

        flow.begin("khởi động hệ thống", "Bật toàn bộ dịch vụ")
        flow.check("khởi động hệ thống", runner.up(on_line=on_line), "Khởi động hệ thống")
        flow.done("khởi động hệ thống")
        flow.wait_health("chờ API", health_waiter, opts.api_base_url, opts.health_timeout_s)

    return flow.finish(body)


def _backup_source_args(runner: ComposeRunner, opts: RestoreOptions) -> tuple[list[str], list[str]]:
    """(đối số `volumes` cho `run_once`, đối số `--dir` cho `co2.backup`).

    Thư mục nguồn trùng `BACKUP_HOST_DIR` thì dùng luôn `/backups` đã gắn sẵn trong service `api`; khác thì gắn
    thêm vào `SOURCE_MOUNT` và chỉ cho CLI bằng `--dir`.
    """
    host_dir = opts.host_backup_dir or effective_backup_host_dir(runner)
    if _same_dir(opts.backup_dir, host_dir):
        return [], []
    return [f"{_docker_path(opts.backup_dir)}:{SOURCE_MOUNT}"], ["--dir", SOURCE_MOUNT]


def _stop_blocking_services(flow: _Flow, databases: Sequence[str], on_line) -> None:
    """Dừng `api` và `airflow-*` đang chạy khi sắp thay CSDL `co2`/`airflow` (kết nối đang mở làm
    `drop_database` thất bại)."""
    step = "dừng dịch vụ"
    if not {"co2", "airflow"} & set(databases):
        return
    flow.begin(step, "Dừng api và airflow-* để thay CSDL")
    running = [
        s.service
        for s in flow.runner.ps()
        if s.running and (s.service == API_SERVICE or s.service.startswith("airflow-"))
    ]
    if not running:
        flow.skip(step, "Không có dịch vụ nào đang chạy")
        return
    flow.check(step, flow.runner.stop(running, on_line=on_line), "Dừng dịch vụ")
    flow.done(step, ", ".join(running))


# ---------------------------------------------------------------- khởi tạo trắng
def init_fresh(
    runner: ComposeRunner,
    opts: FreshOptions | None = None,
    *,
    on_step: StepCallback | None = None,
    on_line: Callable[[str], None] | None = None,
    health_waiter: HealthWaiter = wait_for_api_health,
) -> InitResult:
    """Khởi tạo hệ thống trắng: bật stack, chạy migration, tùy chọn nạp dữ liệu trạm."""
    opts = opts or FreshOptions()
    flow = _Flow(runner, on_step)

    def body() -> None:
        flow.begin("khởi động hệ thống", "Bật toàn bộ dịch vụ (lần đầu có thể build image rất lâu)")
        flow.check(
            "khởi động hệ thống",
            runner.up(build=opts.build, dask_workers=opts.dask_workers, on_line=on_line),
            "Khởi động hệ thống",
        )
        flow.done("khởi động hệ thống")

        flow.begin("migration", "alembic upgrade head (tạo PostGIS và schema)")
        flow.check(
            "migration",
            runner.exec_cmd(API_SERVICE, ["alembic", "upgrade", "head"], on_line=on_line),
            "Chạy migration",
        )
        flow.done("migration")

        if opts.include_stations:
            _load_stations(flow, opts, on_line)

        flow.wait_health("chờ API", health_waiter, opts.api_base_url, opts.health_timeout_s)

    return flow.finish(body)


def _load_stations(flow: _Flow, opts: FreshOptions, on_line) -> None:
    runner = flow.runner
    root = runner.repo_root if runner.repo_root is not None else runner.project_dir.parent
    stations = opts.stations_dir or (root / "stations")
    step = "nạp dữ liệu trạm"
    if not stations.is_dir() or not any(stations.glob("*.csv")):
        flow.skip(step, f"Không có thư mục stations/ chứa CSV tại {stations}")
        flow.warn(f"Bỏ qua dữ liệu trạm: không tìm thấy CSV trong {stations}")
        return
    flow.begin(step, "Nhập CSV trạm vào RAW rồi xử lý")
    flow.check(
        step,
        runner.run_once(
            API_SERVICE,
            ["python", "-m", "co2.stations", "ingest", "--src", STATIONS_MOUNT],
            volumes=[f"{_docker_path(stations)}:{STATIONS_MOUNT}:ro"],
            on_line=on_line,
        ),
        "Nhập dữ liệu trạm (ingest)",
    )
    flow.check(
        step,
        runner.run_once(API_SERVICE, ["python", "-m", "co2.stations", "process"], on_line=on_line),
        "Xử lý dữ liệu trạm (process)",
    )
    flow.done(step)
