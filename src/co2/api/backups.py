"""Quản trị backup (`/admin/backups`): xem lịch sử và bấm tạo backup, hai loại độc lập.

- `…/db`    snapshot `pg_dump` của Postgres (`co2.backup.db`)
- `…/files` gương tăng dần của các bucket S3 (`co2.backup.files`)

API **không tự làm** backup: nút bấm khởi chạy đúng lệnh CLI `python -m co2.backup <loại> create` trong một
tiến trình con (`co2.backup.jobs.spawn`), nên bấm nút và gõ lệnh là cùng một đường mã; tiến độ đọc từ
`status/<loại>.json` mà tiến trình con ghi. Tiến trình con sống sót khi một request kết thúc nhưng không sống
sót khi container `api` khởi động lại (lần sau chỉ chép tiếp phần còn thiếu).

**Không có** endpoint khôi phục hay tải dump: khôi phục phá hủy dữ liệu và cần dừng dịch vụ (dùng CLI);
dump chứa băm mật khẩu và connection mã hóa của Airflow nên không đưa qua HTTP.
"""

from __future__ import annotations

import logging
import os
import shutil
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from co2.backup import db as dbmod
from co2.backup import files as filesmod
from co2.backup import jobs, lock
from co2.backup.config import BackupSettings, check_bucket_name
from co2.backup.errors import BackupError
from co2.backup.layout import Layout, check_id, new_id
from co2.backup.status import current_job
from co2.storage.config import ConfigError

log = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/backups", tags=["admin"])


# ---------------------------------------------------------------- mô hình trả về
class JobOut(BaseModel):
    """Lần chạy gần nhất của một loại backup (có thể đang chạy).

    `state`: running | ok | partial | error | interrupted (đang chạy mà tiến trình đã chết)."""

    kind: str
    id: str
    op: str = "create"  # create | verify | restore (hai loại sau chỉ từ CLI)
    state: str
    trigger: str = "cli"  # cli | api
    phase: str = ""
    message: str = ""
    progress: float | None = None
    started_at: datetime | None = None
    updated_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    summary: dict[str, Any] | None = None


class DiskOut(BaseModel):
    free_bytes: int
    total_bytes: int


class DbEntryOut(BaseModel):
    name: str
    size_bytes: int
    sha256: str


class DbVerifyOut(BaseModel):
    """Kết quả `db verify` gần nhất của snapshot (chạy bằng CLI)."""

    checked_at: datetime
    ok: bool
    restore_drill: bool  # true: đã khôi phục thử vào CSDL tạm; false: chỉ kiểm SHA-256
    databases: list[dict[str, Any]]


class DbSnapshotOut(BaseModel):
    id: str
    created_at: datetime
    duration_s: float | None = None
    trigger: str = "cli"
    server_version: str | None = None
    databases: list[DbEntryOut]
    skipped: list[str] = []  # CSDL được yêu cầu nhưng chưa tồn tại (vd mlflow)
    total_bytes: int
    verify: DbVerifyOut | None = None


class DbBackupsOut(BaseModel):
    dir: str
    disk: DiskOut
    keep: int  # số snapshot giữ lại
    databases: list[str]  # CSDL được sao lưu
    job: JobOut | None
    snapshots: list[DbSnapshotOut]  # mới nhất trước


class MirrorBucketOut(BaseModel):
    bucket: str
    objects: int
    bytes: int
    last_sync: datetime | None


class BucketRunOut(BaseModel):
    bucket: str
    listed: int
    copied: int
    skipped: int
    pruned: int
    bytes_copied: int
    bytes_total: int
    errors: int
    error_samples: list[str] = []


class FilesRunOut(BaseModel):
    """Một lần backup file. `state`: ok | partial (có object lỗi, sẽ chép lại lần sau) | error."""

    id: str
    state: str
    trigger: str = "cli"
    prune: bool = False
    started_at: datetime
    finished_at: datetime
    duration_s: float
    buckets: list[BucketRunOut]
    failed_buckets: dict[str, str] = {}  # bucket không đọc được -> lý do
    totals: dict[str, int]
    error: str | None = None


class FilesBackupsOut(BaseModel):
    dir: str
    disk: DiskOut
    buckets: list[str]  # bucket được sao lưu
    job: JobOut | None
    mirror: list[MirrorBucketOut]  # gương hiện có, theo chỉ mục
    runs: list[FilesRunOut]  # mới nhất trước
    verify: dict[str, Any] | None = None  # kết quả `files verify` gần nhất (CLI)


class FilesBackupIn(BaseModel):
    buckets: list[str] | None = Field(
        default=None, description="Chỉ sao lưu các bucket này (mặc định: tất cả bucket cấu hình)"
    )
    prune: bool = Field(
        default=False, description="Xóa khỏi gương các file đã biến mất ở nguồn (mặc định giữ lại)"
    )


class StartedOut(BaseModel):
    kind: str
    id: str  # mã lần chạy; theo dõi ở `job` của GET tương ứng
    state: str = "running"


# ---------------------------------------------------------------- tiện ích
def _context(request: Request) -> tuple[BackupSettings, Layout]:
    backup_dir = request.app.state.settings.backup_dir
    if not backup_dir:
        raise HTTPException(
            503, "Chưa cấu hình thư mục backup (đặt API_BACKUP_DIR hoặc BACKUP_DIR)"
        )
    try:
        settings = BackupSettings.from_env({**os.environ, "BACKUP_DIR": backup_dir})
        layout = Layout(settings.root)
        layout.ensure()
    except (ConfigError, BackupError) as exc:
        raise HTTPException(503, str(exc)) from exc
    return settings, layout


def _disk(layout: Layout) -> DiskOut:
    usage = shutil.disk_usage(layout.root)
    return DiskOut(free_bytes=usage.free, total_bytes=usage.total)


def _job(layout: Layout, kind: str) -> JobOut | None:
    data = current_job(layout, kind)
    if data is None:
        return None
    try:
        return JobOut.model_validate(data)
    except ValidationError:
        log.warning("status/%s.json không đúng định dạng, bỏ qua", kind)
        return None


def _start(request: Request, kind: str, args: list[str]) -> StartedOut:
    settings, layout = _context(request)
    busy = HTTPException(409, f"Đang có một lần backup '{kind}' chạy, chờ nó xong rồi bấm lại")
    if lock.holder(layout.lock_file(kind)) is not None:
        raise busy
    run_id = new_id()
    try:
        proc = jobs.spawn(settings, kind, args, run_id=run_id)
    except OSError as exc:
        log.error("Không khởi chạy được backup %s: %s", kind, exc)
        raise HTTPException(500, "Không khởi chạy được tiến trình backup") from exc
    outcome = jobs.wait_started(proc, layout, kind)
    if outcome == "busy":
        raise busy
    if outcome == "failed":
        raise HTTPException(
            500, f"Tiến trình backup thoát lỗi ngay khi khởi động; xem logs/{kind}-{run_id}.log"
        )
    return StartedOut(kind=kind, id=run_id)


def _checked(value: str) -> str:
    try:
        return check_id(value)
    except BackupError as exc:
        raise HTTPException(422, str(exc)) from exc


# ---------------------------------------------------------------- backup DB
@router.get("/db", response_model=DbBackupsOut)
def list_db_backups(request: Request) -> DbBackupsOut:
    jobs.reap()
    settings, layout = _context(request)
    snapshots = []
    for m in dbmod.list_db_backups(layout):
        try:
            snapshots.append(DbSnapshotOut.model_validate(m))
        except ValidationError:
            log.warning("Bỏ qua manifest snapshot %s: không đúng định dạng", m.get("id"))
    return DbBackupsOut(
        dir=str(layout.root),
        disk=_disk(layout),
        keep=settings.keep,
        databases=list(settings.databases),
        job=_job(layout, "db"),
        snapshots=snapshots,
    )


@router.post("/db", response_model=StartedOut, status_code=202)
def create_db_backup(request: Request) -> StartedOut:
    """Khởi chạy backup DB (202). 409 nếu một lần backup DB khác đang chạy."""
    return _start(request, "db", [])


@router.get("/db/{snapshot_id}", response_model=DbSnapshotOut)
def get_db_backup(snapshot_id: str, request: Request) -> DbSnapshotOut:
    _settings, layout = _context(request)
    m = dbmod.get_db_backup(layout, _checked(snapshot_id))
    if m is None:
        raise HTTPException(404, f"Không có snapshot DB {snapshot_id}")
    return DbSnapshotOut.model_validate(m)


# ---------------------------------------------------------------- backup file
@router.get("/files", response_model=FilesBackupsOut)
def list_files_backups(request: Request) -> FilesBackupsOut:
    jobs.reap()
    settings, layout = _context(request)
    runs = []
    for r in filesmod.list_runs(layout):
        try:
            runs.append(FilesRunOut.model_validate(r))
        except ValidationError:
            log.warning("Bỏ qua hồ sơ backup file %s: không đúng định dạng", r.get("id"))
    return FilesBackupsOut(
        dir=str(layout.root),
        disk=_disk(layout),
        buckets=list(settings.buckets),
        job=_job(layout, "files"),
        mirror=[
            MirrorBucketOut.model_validate(s)
            for s in filesmod.mirror_stats(layout, settings.buckets)
        ],
        runs=runs,
        verify=filesmod.last_verify(layout),
    )


@router.post("/files", response_model=StartedOut, status_code=202)
def create_files_backup(request: Request, body: FilesBackupIn | None = None) -> StartedOut:
    """Khởi chạy backup file (202). `buckets` phải nằm trong danh sách đã cấu hình (`BACKUP_BUCKETS`).
    409 nếu một lần backup file khác đang chạy."""
    settings, _layout = _context(request)
    body = body or FilesBackupIn()
    args: list[str] = []
    if body.buckets is not None:
        if not body.buckets:
            raise HTTPException(422, "buckets không được rỗng (bỏ trống để chọn tất cả)")
        for b in body.buckets:
            try:
                check_bucket_name(b)
            except ConfigError as exc:
                raise HTTPException(422, str(exc)) from exc
            if b not in settings.buckets:
                raise HTTPException(
                    422,
                    f"Bucket '{b}' không nằm trong danh sách sao lưu: {', '.join(settings.buckets)}",
                )
            args += ["--bucket", b]
    if body.prune:
        args.append("--prune")
    return _start(request, "files", args)


@router.get("/files/{run_id}", response_model=FilesRunOut)
def get_files_backup(run_id: str, request: Request) -> FilesRunOut:
    _settings, layout = _context(request)
    run = filesmod.get_run(layout, _checked(run_id))
    if run is None:
        raise HTTPException(404, f"Không có lần backup file {run_id}")
    return FilesRunOut.model_validate(run)
