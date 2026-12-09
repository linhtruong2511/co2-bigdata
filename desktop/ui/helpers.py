"""Hàm thuần hỗ trợ GUI (tìm thư mục dự án, dựng URL dịch vụ, định dạng lựa chọn, kiểm tra form).

Tách khỏi `tkinter` để unit test độc lập không cần cửa sổ đồ họa.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from desktop.core._util import format_bytes
from desktop.core.backup_inspect import BucketMirror, DbSnapshot
from desktop.core.compose import COMPOSE_RELATIVE
from desktop.core.preflight import DEFAULT_PORTS
from desktop.core.user_setup import UserSetupError, normalize_username, validate_password


@dataclass(frozen=True)
class ServiceUrls:
    web: str
    api: str
    api_docs: str
    airflow: str
    dask: str


def is_valid_repo_root(path: Path | str) -> bool:
    """`path` hợp lệ khi chứa `deploy/docker-compose.yml`."""
    try:
        return (Path(path) / COMPOSE_RELATIVE).is_file()
    except OSError:
        return False


def discover_repo_root(
    explicit: Path | str | None = None,
    *,
    cwd: Path | str | None = None,
    module_file: Path | str | None = None,
    frozen: bool | None = None,
    executable: Path | str | None = None,
) -> Path | None:
    """Tìm thư mục gốc dự án chứa `deploy/docker-compose.yml` theo thứ tự ưu tiên."""
    candidates: list[Path] = []
    if explicit is not None and str(explicit).strip():
        candidates.append(Path(explicit))

    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        exe_dir = Path(executable or sys.executable).resolve().parent
        # Khi đặt exe tại `<repo>/desktop/dist/CO2Launcher.exe` hoặc `<repo>/CO2Launcher.exe`
        candidates.extend([exe_dir, exe_dir.parent, exe_dir.parent.parent])

    here = Path(module_file or __file__).resolve().parent
    candidates.extend([here, here.parent, here.parent.parent])

    cur = Path(cwd or Path.cwd()).resolve()
    candidates.extend([cur, *cur.parents])

    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if is_valid_repo_root(resolved):
            return resolved
    return None


def effective_ports(env_values: Mapping[str, str]) -> dict[str, int]:
    """Đọc 8 cổng từ `deploy/.env` (thiếu/sai định dạng thì quay về `DEFAULT_PORTS`)."""
    out = dict(DEFAULT_PORTS)
    for key in DEFAULT_PORTS:
        raw = env_values.get(key, "").strip()
        if raw.isdigit():
            val = int(raw)
            if 1 <= val <= 65535:
                out[key] = val
    return out


def build_service_urls(env_values: Mapping[str, str]) -> ServiceUrls:
    """Dựng URL các giao diện web dựa theo cổng đang cấu hình."""
    ports = effective_ports(env_values)
    api = f"http://127.0.0.1:{ports['API_PORT']}"
    return ServiceUrls(
        web=f"http://127.0.0.1:{ports['WEB_PORT']}",
        api=api,
        api_docs=f"{api}/api/v1/docs",
        airflow=f"http://127.0.0.1:{ports['AIRFLOW_PORT']}",
        dask=f"http://127.0.0.1:{ports['DASK_DASHBOARD_PORT']}",
    )


def format_snapshot_label(snap: DbSnapshot) -> str:
    """Nhãn hiển thị trong Combobox chọn snapshot DB."""
    dbs = ", ".join(snap.restorable_databases) or "không có dump hợp lệ"
    if snap.verified is True:
        verify_txt = "đã diễn tập OK"
    elif snap.verified is False:
        verify_txt = "diễn tập lỗi"
    else:
        verify_txt = "chưa verify"
    size_txt = format_bytes(snap.total_bytes) if snap.total_bytes else "?"
    return f"{snap.id}  |  {dbs}  |  {size_txt}  |  {verify_txt}"


def format_bucket_label(bucket: BucketMirror) -> str:
    """Nhãn hiển thị cho mỗi checkbox bucket S3."""
    if not bucket.has_data:
        return f"{bucket.bucket} (trống — không có tệp trên đĩa)"
    status = "đủ" if bucket.complete else f"thiếu {bucket.missing_objects} tệp so với chỉ mục"
    return f"{bucket.bucket} ({bucket.disk_files} tệp, {format_bytes(bucket.disk_bytes)}, {status})"


def validate_user_form(username: str, password: str, confirm: str) -> tuple[str, str]:
    """Kiểm tra đầu vào tạo admin; trả `(username_chuan_hoa, password)` hoặc ném `UserSetupError`."""
    name = normalize_username(username)
    validate_password(password)
    if password != confirm:
        raise UserSetupError("Hai lần nhập mật khẩu không khớp")
    return name, password


def default_backup_dir(repo_root: Path | str, env_values: Mapping[str, str]) -> Path:
    """Thư mục backup mặc định để gợi ý trên giao diện."""
    root = Path(repo_root)
    raw = env_values.get("BACKUP_HOST_DIR", "").strip()
    if not raw:
        return (root / "backups").resolve()
    p = Path(raw)
    if p.is_absolute():
        return p
    return (root / "deploy" / p).resolve()
