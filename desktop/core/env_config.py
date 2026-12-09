"""Sinh và cập nhật `.env` ở gốc repo (từ `.env.example`): hạ tầng, cổng, secret và tài khoản Earthdata (tùy chọn).

Quy tắc an toàn:
  * Đã có `.env` với secret thật thì **giữ nguyên** secret cũ (đổi `POSTGRES_PASSWORD` hay khóa Fernet
    khi volume đã khởi tạo sẽ làm hỏng truy cập dữ liệu cũ); chỉ sinh mới khi thiếu/là giá trị mẫu `doi_*`,
    hoặc khi người dùng yêu cầu rõ `regenerate_secrets=True` (kèm cảnh báo trong kết quả).
  * Không bao giờ ghi giá trị secret ra log, `repr` hay thông báo lỗi; `EnvPlan` che giá trị khi in.
  * Giữ nguyên chú thích và khóa lạ của tệp có sẵn; chỉ thay các dòng cần đổi. Ghi nguyên tử và để lại
    `.env.bak` (đã bị `.gitignore` chặn) trước khi đè tệp đang có.
"""

from __future__ import annotations

import base64
import contextlib
import os
import re
import secrets
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from desktop.core.preflight import DEFAULT_PORTS, PORT_VARIABLES

ENV_NAME = ".env"
EXAMPLE_NAME = ".env.example"
BACKUP_SUFFIX = ".bak"

# Thứ tự = thứ tự báo cáo; hai khóa Airflow + khóa API không được dùng lại cho nhau (đã sinh riêng).
SECRET_KEYS = (
    "API_JWT_SECRET",
    "AIRFLOW_JWT_SECRET",
    "AIRFLOW_FERNET_KEY",
    "POSTGRES_PASSWORD",
    "S3_ACCESS_KEY",
    "S3_SECRET_KEY",
)
_MIN_LENGTH = {"API_JWT_SECRET": 32, "AIRFLOW_JWT_SECRET": 32}  # API từ chối khóa ngắn hơn 32 ký tự

# Cài đặt người dùng được chỉnh qua `settings` (ngoài secret)
USER_SETTING_KEYS = (
    *PORT_VARIABLES,
    "BACKUP_HOST_DIR",
    "BACKUP_KEEP",
    "DASK_WORKER_MEMORY",
    "SEAWEEDFS_TAG",
)

# Compose không có mặc định cho các biến này (thiếu thì tên image/cổng bị rỗng), nên luôn ghi ra.
_REQUIRED_PORTS = ("POSTGRES_PORT", "S3_PORT", "SEAWEEDFS_PORT", "SEAWEEDFS_FILER_PORT")
_DEFAULT_SEAWEEDFS_TAG = "latest"

EARTHDATA_KEYS = ("EARTHDATA_USERNAME", "EARTHDATA_PASSWORD", "EARTHDATA_TOKEN")
GOSAT2_KEYS = ("GOSAT2_USER", "GOSAT2_PASSWORD")  # NIES SFTP (nguồn gosat2)
CDS_KEYS = ("CDSAPI_KEY", "CDSAPI_URL")  # Copernicus CDS (nguồn era5)
#: Mọi khóa tài khoản nguồn dữ liệu (tùy chọn) mà màn Cấu hình `.env` cho nhập; Compose chuyển cho airflow-scheduler
SOURCE_ACCOUNT_KEYS = EARTHDATA_KEYS + GOSAT2_KEYS + CDS_KEYS

_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_SAFE_VALUE_RE = re.compile(r"^[A-Za-z0-9_@%+=:,./-]*$")
_MEMORY_RE = re.compile(r"^\d+(\.\d+)?(B|[KMGT]i?B)$")
_TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")


class EnvConfigError(ValueError):
    """Cấu hình sai (khóa lạ, cổng trùng/không hợp lệ, giá trị không ghi được vào `.env`)."""


# ---------------------------------------------------------------- đọc/ghi định dạng .env
def parse_env(text: str) -> dict[str, str]:
    """Đọc `KEY=VALUE` (bỏ dòng trống/chú thích, tiền tố `export`, nháy đơn/kép, chú thích cuối dòng sau
    khoảng trắng đối với giá trị không nháy). Khóa lặp: dòng sau thắng (giống Compose)."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        m = _LINE_RE.match(raw)
        if m:
            out[m.group(1)] = _parse_value(m.group(2))
    return out


def _parse_value(raw: str) -> str:
    value = raw.strip()
    if value[:1] == "'":
        end = value.find("'", 1)
        if end > 0:
            return value[1:end]  # nháy đơn: nguyên văn
    elif value[:1] == '"':
        out: list[str] = []
        i = 1
        while i < len(value):
            c = value[i]
            if c == "\\" and value[i + 1 : i + 2] in ("\\", '"', "$"):
                out.append(value[i + 1])
                i += 2
                continue
            if c == '"':
                return "".join(out)
            out.append(c)
            i += 1
    comment = re.search(r"\s#", value)
    return (value[: comment.start()] if comment else value).strip()


def format_env_value(value: str) -> str:
    """Biểu diễn `value` trong `.env` sao cho Compose và python-dotenv đọc lại đúng nguyên văn."""
    if "\n" in value or "\r" in value or "\x00" in value:
        raise EnvConfigError("Giá trị không được chứa ký tự xuống dòng")
    if _SAFE_VALUE_RE.fullmatch(value):
        return value
    if "'" not in value:
        return f"'{value}'"  # nháy đơn: Compose không nội suy `$` bên trong
    if "$" in value:
        raise EnvConfigError(
            "Giá trị chứa cả dấu nháy đơn (') và ký tự $ nên không ghi được vào .env"
        )
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def apply_values(text: str, values: Mapping[str, str]) -> str:
    """Đặt `KEY=VALUE` vào `text`, giữ nguyên mọi dòng khác: thay dòng đang hoạt động (cuối cùng) của khóa;
    nếu không có thì bỏ chú thích ở dòng `# KEY=...` đầu tiên; nếu vẫn không có thì thêm cuối tệp."""
    lines = text.splitlines()
    appended: list[str] = []
    for key, value in values.items():
        new_line = f"{key}={format_env_value(value)}"
        active = [
            i
            for i, ln in enumerate(lines)
            if (m := _LINE_RE.match(ln)) and m.group(1) == key and not ln.lstrip().startswith("#")
        ]
        if active:
            lines[active[-1]] = new_line
            continue
        commented = re.compile(rf"^\s*#\s*{re.escape(key)}\s*=")
        spot = next((i for i, ln in enumerate(lines) if commented.match(ln)), None)
        if spot is not None:
            lines[spot] = new_line
        else:
            appended.append(new_line)
    if appended:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("# Thêm bởi ứng dụng Desktop")
        lines.extend(appended)
    return "\n".join(lines) + "\n"


def write_text_atomic(path: Path, text: str, *, backup: bool = True) -> None:
    """Ghi UTF-8 (LF) qua tệp tạm rồi `os.replace`; nếu `path` đã có nội dung khác thì chép sang `.bak` trước."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
    if backup and path.is_file():
        try:
            same = path.read_bytes() == data
        except OSError:
            same = False
        if same:
            return
        shutil.copy2(path, path.with_name(path.name + BACKUP_SUFFIX))
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        with contextlib.suppress(OSError):  # Windows không hỗ trợ chmod kiểu POSIX; bỏ qua
            tmp.chmod(0o600)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8-sig")  # Notepad có thể lưu kèm BOM
    except FileNotFoundError:
        return None


# ---------------------------------------------------------------- sinh secret
def generate_secret(key: str) -> str:
    """Sinh giá trị ngẫu nhiên đúng định dạng cho một khóa trong `SECRET_KEYS`."""
    if key in ("API_JWT_SECRET", "AIRFLOW_JWT_SECRET"):
        return secrets.token_hex(32)
    if key == "AIRFLOW_FERNET_KEY":
        return base64.urlsafe_b64encode(os.urandom(32)).decode()
    if key == "POSTGRES_PASSWORD":
        return secrets.token_urlsafe(
            24
        )  # chỉ gồm A-Za-z0-9-_: an toàn khi nằm trong URL kết nối của Airflow
    if key == "S3_ACCESS_KEY":
        return secrets.token_hex(10)
    if key == "S3_SECRET_KEY":
        return secrets.token_urlsafe(32)
    raise KeyError(key)


def is_placeholder(value: str | None) -> bool:
    """Thiếu, rỗng hoặc là giá trị mẫu `doi_*` của `.env.example`."""
    return value is None or not value.strip() or value.strip().startswith("doi_")


def _is_valid_fernet(value: str) -> bool:
    try:
        return len(base64.urlsafe_b64decode(value.encode())) == 32
    except ValueError:
        return False


def _secret_usable(key: str, value: str | None) -> bool:
    if is_placeholder(value):
        return False
    if len(value) < _MIN_LENGTH.get(key, 1):
        return False
    return _is_valid_fernet(value) if key == "AIRFLOW_FERNET_KEY" else True


# ---------------------------------------------------------------- kiểm cài đặt người dùng
def _check_port(name: str, value: object) -> str:
    try:
        port = int(str(value).strip())
    except ValueError:
        raise EnvConfigError(f"{name} phải là số nguyên, nhận được {value!r}") from None
    if not 1 <= port <= 65535:
        raise EnvConfigError(f"{name} phải từ 1 đến 65535, nhận được {port}")
    return str(port)


def _check_setting(name: str, value: object) -> str:
    text = str(value).strip()
    if name in PORT_VARIABLES:
        return _check_port(name, text)
    if name == "BACKUP_HOST_DIR":
        # Docker Desktop/Compose nhận dấu `/` trên Windows; tránh `\` bị hiểu là ký tự thoát
        return text.replace("\\", "/")
    if name == "BACKUP_KEEP":
        if not text.isdigit() or int(text) < 0:
            raise EnvConfigError(f"BACKUP_KEEP phải là số nguyên >= 0, nhận được {text!r}")
        return str(int(text))
    if name == "DASK_WORKER_MEMORY":
        if not _MEMORY_RE.fullmatch(text):
            raise EnvConfigError(f"DASK_WORKER_MEMORY phải dạng 3GiB/512MiB, nhận được {text!r}")
        return text
    if name == "SEAWEEDFS_TAG":
        if not _TAG_RE.fullmatch(text):
            raise EnvConfigError(f"SEAWEEDFS_TAG không hợp lệ: {text!r}")
        return text
    raise AssertionError(name)  # pragma: no cover - khóa lạ đã bị chặn ở `plan_deploy_env`


# ---------------------------------------------------------------- kế hoạch .env
@dataclass(frozen=True)
class EnvPlan:
    """Kết quả `plan_deploy_env`: nội dung sẽ ghi và báo cáo thay đổi (không chứa giá trị secret khi in)."""

    path: Path
    text: str = field(repr=False)
    values: dict[str, str] = field(repr=False)  # giá trị hiệu lực cuối cùng (có secret)
    existed: bool
    generated: tuple[str, ...]  # secret sinh mới
    kept: tuple[str, ...]  # secret giữ nguyên từ tệp cũ
    updated: tuple[str, ...]  # cài đặt người dùng đã đổi/thêm
    warnings: tuple[str, ...] = ()
    changed: bool = True  # False nếu nội dung đã trùng tệp hiện có

    def ports(self) -> dict[str, int]:
        """Các cổng hiệu lực (kể cả mặc định) để đưa vào `check_ports`."""
        return {k: int(self.values.get(k) or DEFAULT_PORTS[k]) for k in PORT_VARIABLES}

    def masked_values(self) -> dict[str, str]:
        """Giá trị an toàn để hiển thị/ghi log: secret bị che."""
        return {k: ("********" if k in SECRET_KEYS else v) for k, v in self.values.items()}


def plan_deploy_env(
    repo_root: Path | str,
    settings: Mapping[str, object] | None = None,
    *,
    regenerate_secrets: bool = False,
) -> EnvPlan:
    """Tính nội dung `.env` mới mà **chưa ghi** (xem `write_env_plan`).

    `settings`: cài đặt người dùng (`USER_SETTING_KEYS`); giá trị `None`/rỗng bị bỏ qua. Cổng/bộ nhớ/thư mục
    backup không có trong `settings` thì giữ giá trị đang có trong tệp (hoặc mặc định cho 4 cổng Compose bắt buộc).
    """
    root = Path(repo_root)
    example_text = _read_text(root / EXAMPLE_NAME)
    if example_text is None:
        raise EnvConfigError(f"Không tìm thấy {root / EXAMPLE_NAME}")
    env_path = root / ENV_NAME
    current_text = _read_text(env_path)
    existed = current_text is not None
    base_text = current_text if existed else example_text
    current = parse_env(current_text or "")
    template = parse_env(example_text)

    updates: dict[str, str] = {}
    generated: list[str] = []
    kept: list[str] = []
    warnings: list[str] = []

    for key in SECRET_KEYS:
        have = current.get(key)
        if not regenerate_secrets and _secret_usable(key, have):
            kept.append(key)
            continue
        if existed and not is_placeholder(have) and not regenerate_secrets:
            warnings.append(
                f"{key} hiện có không hợp lệ (quá ngắn hoặc sai định dạng) nên được sinh lại."
            )
        updates[key] = generate_secret(key)
        generated.append(key)
    if regenerate_secrets and existed:
        warnings.append(
            "Đã sinh lại secret theo yêu cầu: nếu volume Postgres/SeaweedFS đã khởi tạo bằng secret cũ thì hệ "
            "thống sẽ không truy cập được dữ liệu cũ, và connection mã hóa trong Airflow không đọc lại được."
        )

    given = {k: v for k, v in (settings or {}).items() if v is not None and str(v).strip()}
    unknown = sorted(set(given) - set(USER_SETTING_KEYS))
    if unknown:
        raise EnvConfigError(f"Cài đặt không được hỗ trợ: {', '.join(unknown)}")
    user = {k: _check_setting(k, v) for k, v in given.items()}
    updated = [k for k, v in user.items() if current.get(k) != v]
    updates.update(user)

    # Giá trị Compose bắt buộc phải có
    for key in _REQUIRED_PORTS:
        if key not in updates and not current.get(key, "").strip():
            updates[key] = str(DEFAULT_PORTS[key])
    if "POSTGRES_USER" not in updates and is_placeholder(current.get("POSTGRES_USER")):
        updates["POSTGRES_USER"] = template.get("POSTGRES_USER") or "co2"
    if "SEAWEEDFS_TAG" not in updates and not current.get("SEAWEEDFS_TAG", "").strip():
        updates["SEAWEEDFS_TAG"] = _DEFAULT_SEAWEEDFS_TAG

    values = {**current, **updates}
    ports = {k: int(_check_port(k, values.get(k) or DEFAULT_PORTS[k])) for k in PORT_VARIABLES}
    dup = sorted({n for n, p in ports.items() for m, q in ports.items() if m != n and p == q})
    if dup:
        raise EnvConfigError(f"Các cổng trùng nhau: {', '.join(dup)}")

    to_write = {k: v for k, v in updates.items() if current.get(k) != v}
    text = apply_values(base_text, to_write) if (to_write or not existed) else base_text
    changed = text != (current_text or "")
    return EnvPlan(
        path=env_path,
        text=text,
        values=values,
        existed=existed,
        generated=tuple(generated),
        kept=tuple(kept),
        updated=tuple(updated),
        warnings=tuple(warnings),
        changed=changed,
    )


def write_env_plan(plan: EnvPlan) -> Path:
    """Ghi `plan.text` vào `.env` (nguyên tử, có `.env.bak` nếu đè nội dung khác)."""
    if plan.changed:
        write_text_atomic(plan.path, plan.text)
    return plan.path


def ensure_deploy_env(
    repo_root: Path | str,
    settings: Mapping[str, object] | None = None,
    *,
    regenerate_secrets: bool = False,
) -> EnvPlan:
    """`plan_deploy_env` rồi `write_env_plan`."""
    plan = plan_deploy_env(repo_root, settings, regenerate_secrets=regenerate_secrets)
    write_env_plan(plan)
    return plan


def read_deploy_env(repo_root: Path | str) -> dict[str, str]:
    """Giá trị trong `.env` hiện có (rỗng nếu chưa có tệp). Chứa secret: đừng ghi log."""
    return parse_env(_read_text(Path(repo_root) / ENV_NAME) or "")


# ---------------------------------------------------------------- tài khoản Earthdata (tùy chọn, cùng tệp .env)
def read_earthdata(repo_root: Path | str) -> dict[str, str]:
    """Các khóa Earthdata không rỗng trong `.env`. Chứa mật khẩu/token: đừng ghi log."""
    values = parse_env(_read_text(Path(repo_root) / ENV_NAME) or "")
    return {k: values[k] for k in EARTHDATA_KEYS if values.get(k, "").strip()}


def read_source_accounts(repo_root: Path | str) -> dict[str, str]:
    """Các khóa tài khoản nguồn (Earthdata, GOSAT-2, CDS) không rỗng trong `.env`. Chứa secret: đừng ghi log."""
    values = parse_env(_read_text(Path(repo_root) / ENV_NAME) or "")
    return {k: values[k] for k in SOURCE_ACCOUNT_KEYS if values.get(k, "").strip()}


def save_source_accounts(repo_root: Path | str, values: dict[str, str | None]) -> tuple[str, ...]:
    """Ghi các khóa tài khoản nguồn **không rỗng** vào `.env` (rỗng/None giữ nguyên, không xóa) và giữ
    nguyên mọi khóa khác. Khóa ngoài `SOURCE_ACCOUNT_KEYS` bị từ chối. Trả về tên khóa đã ghi (không phải giá trị)."""
    unknown = sorted(set(values) - set(SOURCE_ACCOUNT_KEYS))
    if unknown:
        raise EnvConfigError(f"Khóa tài khoản không hợp lệ: {', '.join(unknown)}")
    given = {k: v.strip() for k, v in values.items() if v is not None and v.strip()}
    if not given:
        return ()
    path = Path(repo_root) / ENV_NAME
    new_text = apply_values(_read_text(path) or "", given)
    write_text_atomic(path, new_text)
    return tuple(given)


def save_earthdata(
    repo_root: Path | str,
    *,
    username: str | None = None,
    password: str | None = None,
    token: str | None = None,
) -> tuple[str, ...]:
    """Ghi các trường Earthdata **không rỗng** vào `.env` (trường rỗng/None giữ nguyên, không xóa) và
    giữ nguyên mọi khóa khác. Trả về tên các khóa đã ghi (không phải giá trị)."""
    wanted = {
        "EARTHDATA_USERNAME": username,
        "EARTHDATA_PASSWORD": password,
        "EARTHDATA_TOKEN": token,
    }
    given = {k: v.strip() for k, v in wanted.items() if v is not None and v.strip()}
    if not given:
        return ()
    path = Path(repo_root) / ENV_NAME
    text = _read_text(path) or ""
    new_text = apply_values(text, given)
    write_text_atomic(path, new_text)
    return tuple(given)
