"""Bố cục thư mục backup (một nơi duy nhất quy định đường dẫn).

```
<root>/
  db/<id>/{co2,airflow,mlflow}.dump + manifest.json [+ verify.json]   # snapshot (tạo dạng <id>.partial)
  files/mirror/<bucket>/<key...>     # gương tăng dần của S3
  files/index/<bucket>.jsonl         # key, size, etag của lần đồng bộ gần nhất
  files/runs/<id>.json               # lịch sử từng lần backup file
  status/{db,files}.json             # tiến độ lần chạy gần nhất (giao diện đọc)
  .locks/{db,files}.lock             # khóa chống chạy chồng, theo loại
  logs/<loại>-<id>.log               # nhật ký của lần chạy do API khởi chạy
```

`<id>` là thời điểm UTC `YYYYmmddTHHMMSSZ`, nên sắp xếp theo tên là sắp theo thời gian.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from co2.backup.errors import BackupError

KINDS = ("db", "files")

_ID_RE = re.compile(r"^\d{8}T\d{6}Z$")


def new_id(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")


def check_id(value: str) -> str:
    """Chỉ nhận mã `YYYYmmddTHHMMSSZ` (mã đi vào đường dẫn, nên chặn `..` và dấu `/`)."""
    if not _ID_RE.fullmatch(value):
        raise BackupError(f"Mã backup không hợp lệ: {value!r} (dạng YYYYmmddTHHMMSSZ)")
    return value


def check_kind(kind: str) -> str:
    if kind not in KINDS:
        raise BackupError(f"Loại backup không hợp lệ: {kind!r}")
    return kind


@dataclass(frozen=True)
class Layout:
    root: Path

    # --- backup DB
    @property
    def db_root(self) -> Path:
        return self.root / "db"

    def db_snapshot(self, snapshot_id: str) -> Path:
        return self.db_root / check_id(snapshot_id)

    def db_partial(self, snapshot_id: str) -> Path:
        return self.db_root / f"{check_id(snapshot_id)}.partial"

    # --- backup file
    @property
    def files_root(self) -> Path:
        return self.root / "files"

    @property
    def mirror_root(self) -> Path:
        return self.files_root / "mirror"

    def mirror(self, bucket: str) -> Path:
        return self.mirror_root / bucket

    @property
    def index_dir(self) -> Path:
        return self.files_root / "index"

    def index_file(self, bucket: str) -> Path:
        return self.index_dir / f"{bucket}.jsonl"

    @property
    def runs_dir(self) -> Path:
        return self.files_root / "runs"

    def run_file(self, run_id: str) -> Path:
        return self.runs_dir / f"{check_id(run_id)}.json"

    # --- dùng chung
    def status_file(self, kind: str) -> Path:
        return self.root / "status" / f"{check_kind(kind)}.json"

    def lock_file(self, kind: str) -> Path:
        return self.root / ".locks" / f"{check_kind(kind)}.lock"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    def log_file(self, kind: str, run_id: str) -> Path:
        return self.logs_dir / f"{check_kind(kind)}-{check_id(run_id)}.log"

    def ensure(self) -> None:
        """Tạo thư mục gốc và các thư mục con; lỗi quyền ghi được báo rõ thay vì lỗi OS thô."""
        try:
            for d in (
                self.db_root,
                self.mirror_root,
                self.index_dir,
                self.runs_dir,
                self.root / "status",
                self.root / ".locks",
                self.logs_dir,
            ):
                d.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise BackupError(
                f"Không tạo được thư mục backup {self.root} ({exc.strerror or exc}). "
                "Kiểm tra quyền ghi (container chạy bằng uid 10001)."
            ) from exc
