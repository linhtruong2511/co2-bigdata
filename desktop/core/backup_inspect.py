"""Quét thư mục backup do người dùng chọn, theo bố cục của `co2.backup` (xem `co2/backup/layout.py`):

    <root>/db/<id>/{co2,airflow,mlflow}.dump + manifest.json [+ verify.json]
    <root>/files/index/<bucket>.jsonl            # key, size, etag của lần đồng bộ gần nhất
    <root>/files/mirror/<bucket>/<key...>        # gương S3 trên đĩa

Chỉ đọc, không import `co2` và không chạy `pg_dump`. Mặc định kiểm tệp `.dump` bằng **tồn tại + kích thước**
so với manifest (và kết quả `verify.json` nếu có); băm SHA-256 từng dump tốn thời gian nên chỉ làm khi
`check_sha256=True`. Một bucket chỉ được coi là có thể chọn khi gương **thực sự có tệp trên đĩa**.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SNAPSHOT_ID_RE = re.compile(r"^\d{8}T\d{6}Z$")
MANIFEST = "manifest.json"
VERIFY = "verify.json"
KNOWN_BUCKETS = ("raw", "processed", "products", "models")  # `tmp` không được sao lưu
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}$")


@dataclass(frozen=True)
class DumpFile:
    """Một CSDL trong snapshot."""

    name: str
    file: str
    expected_size: int
    sha256: str
    present: bool
    size_ok: bool
    checksum_ok: bool | None = None  # None: chưa băm

    @property
    def restorable(self) -> bool:
        return self.present and self.size_ok and self.checksum_ok is not False


@dataclass(frozen=True)
class DbSnapshot:
    id: str
    path: Path
    manifest_ok: bool
    created_at: str | None = None
    server_version: str | None = None
    total_bytes: int = 0
    databases: tuple[DumpFile, ...] = ()
    skipped: tuple[str, ...] = ()
    verified: bool | None = None  # kết quả `verify.json` (diễn tập khôi phục); None: chưa kiểm
    verified_at: str | None = None
    problems: tuple[str, ...] = ()

    @property
    def restorable_databases(self) -> tuple[str, ...]:
        """Tên CSDL có tệp dump đủ điều kiện để khôi phục."""
        return tuple(d.name for d in self.databases if d.restorable) if self.manifest_ok else ()

    @property
    def database_names(self) -> tuple[str, ...]:
        return tuple(d.name for d in self.databases)


@dataclass(frozen=True)
class BucketMirror:
    bucket: str
    indexed_objects: int  # theo chỉ mục `files/index/<bucket>.jsonl`
    indexed_bytes: int
    disk_files: int  # tệp thực sự có trong `files/mirror/<bucket>/`
    disk_bytes: int
    last_sync: str | None = None

    @property
    def has_data(self) -> bool:
        """Gương có tệp trên đĩa: UI chỉ cho tick chọn khi đúng."""
        return self.disk_files > 0

    @property
    def complete(self) -> bool:
        """Chỉ mục khớp số tệp trên đĩa (thiếu tệp nghĩa là gương dở dang hoặc bị xóa bớt)."""
        return self.disk_files >= self.indexed_objects

    @property
    def missing_objects(self) -> int:
        return max(0, self.indexed_objects - self.disk_files)


@dataclass(frozen=True)
class BackupScan:
    root: Path
    exists: bool
    snapshots: tuple[DbSnapshot, ...] = ()  # mới nhất trước
    buckets: tuple[BucketMirror, ...] = ()
    warnings: tuple[str, ...] = field(default=())

    @property
    def is_backup(self) -> bool:
        """Có ít nhất một snapshot DB hoặc một bucket có dữ liệu."""
        return bool(self.snapshots) or any(b.has_data for b in self.buckets)

    @property
    def selectable_buckets(self) -> tuple[str, ...]:
        return tuple(b.bucket for b in self.buckets if b.has_data)

    def snapshot(self, snapshot_id: str) -> DbSnapshot | None:
        return next((s for s in self.snapshots if s.id == snapshot_id), None)

    def bucket(self, name: str) -> BucketMirror | None:
        return next((b for b in self.buckets if b.bucket == name), None)

    def latest_snapshot_with(self, databases: tuple[str, ...] = ()) -> DbSnapshot | None:
        """Snapshot mới nhất có đủ `databases` ở trạng thái khôi phục được."""
        need = set(databases)
        return next((s for s in self.snapshots if need <= set(s.restorable_databases)), None)


# ---------------------------------------------------------------- tiện ích
def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _safe_file_name(name: object) -> str | None:
    """Tên tệp dump từ manifest: chỉ nhận tên đơn giản (manifest không đáng tin để đi ra ngoài thư mục)."""
    if isinstance(name, str) and name and name == Path(name).name and name not in (".", ".."):
        return name
    return None


# ---------------------------------------------------------------- snapshot DB
def _scan_snapshot(path: Path, *, check_sha256: bool) -> DbSnapshot:
    sid = path.name
    manifest = _read_json(path / MANIFEST)
    if manifest is None:
        return DbSnapshot(sid, path, False, problems=("thiếu hoặc hỏng manifest.json",))

    verify = _read_json(path / VERIFY)
    problems: list[str] = []
    dumps: list[DumpFile] = []
    entries = manifest.get("databases")
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        file_name = _safe_file_name(entry.get("file"))
        if not isinstance(name, str) or file_name is None:
            problems.append("mục CSDL trong manifest không hợp lệ")
            continue
        expected = entry.get("size_bytes")
        expected = expected if isinstance(expected, int) else -1
        sha = entry.get("sha256") if isinstance(entry.get("sha256"), str) else ""
        dump = path / file_name
        present = dump.is_file()
        size_ok = present and dump.stat().st_size == expected
        checksum_ok: bool | None = None
        if check_sha256 and size_ok and sha:
            checksum_ok = sha256_file(dump) == sha
        if not present:
            problems.append(f"{name}: thiếu tệp {file_name}")
        elif not size_ok:
            problems.append(f"{name}: kích thước tệp không khớp manifest")
        elif checksum_ok is False:
            problems.append(f"{name}: SHA-256 không khớp manifest")
        dumps.append(DumpFile(name, file_name, expected, sha, present, size_ok, checksum_ok))

    if not dumps:
        problems.append("snapshot không có CSDL nào")
    skipped = manifest.get("skipped")
    total = manifest.get("total_bytes")
    return DbSnapshot(
        id=sid,
        path=path,
        manifest_ok=True,
        created_at=manifest.get("created_at")
        if isinstance(manifest.get("created_at"), str)
        else None,
        server_version=manifest.get("server_version")
        if isinstance(manifest.get("server_version"), str)
        else None,
        total_bytes=total if isinstance(total, int) else 0,
        databases=tuple(dumps),
        skipped=tuple(str(s) for s in skipped) if isinstance(skipped, list) else (),
        verified=bool(verify.get("ok")) if verify is not None and "ok" in verify else None,
        verified_at=verify.get("checked_at")
        if verify and isinstance(verify.get("checked_at"), str)
        else None,
        problems=tuple(problems),
    )


def scan_db_snapshots(root: Path, *, check_sha256: bool = False) -> list[DbSnapshot]:
    """Các snapshot hoàn tất trong `<root>/db/` (bỏ `*.partial`), mới nhất trước."""
    db_root = root / "db"
    try:
        children = [p for p in db_root.iterdir() if p.is_dir() and SNAPSHOT_ID_RE.fullmatch(p.name)]
    except FileNotFoundError:
        return []
    return [_scan_snapshot(p, check_sha256=check_sha256) for p in sorted(children, reverse=True)]


# ---------------------------------------------------------------- gương S3
def _read_index(path: Path) -> tuple[int, int]:
    """(số object, tổng byte) theo chỉ mục; dòng hỏng (ghi dở) bị bỏ qua như `co2.backup.s3mirror.read_index`."""
    objects: dict[str, int] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return 0, 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
            objects[d["key"]] = int(d["size"])
        except (ValueError, KeyError, TypeError):
            continue
    return len(objects), sum(objects.values())


def _walk_files(root: Path) -> tuple[int, int]:
    """(số tệp, tổng byte) dưới `root`; không theo liên kết thư mục, bỏ qua thư mục không đọc được."""
    files = size = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            files += 1
                            size += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return files, size


def scan_mirror(root: Path) -> list[BucketMirror]:
    """Trạng thái gương từng bucket: hợp của bucket có chỉ mục, có thư mục gương và các bucket mặc định."""
    index_dir = root / "files" / "index"
    mirror_dir = root / "files" / "mirror"
    names: list[str] = list(KNOWN_BUCKETS)
    for base, suffix in ((index_dir, ".jsonl"), (mirror_dir, "")):
        try:
            for p in sorted(base.iterdir()):
                name = p.stem if suffix else p.name
                if (
                    (p.is_file() if suffix else p.is_dir())
                    and _BUCKET_RE.fullmatch(name)
                    and name not in names
                ):
                    names.append(name)
        except FileNotFoundError:
            continue
    out = []
    for name in names:
        index_path = index_dir / f"{name}.jsonl"
        indexed, indexed_bytes = _read_index(index_path)
        files, size = _walk_files(mirror_dir / name) if (mirror_dir / name).is_dir() else (0, 0)
        last_sync = None
        if index_path.is_file():
            last_sync = datetime.fromtimestamp(index_path.stat().st_mtime, UTC).isoformat()
        out.append(BucketMirror(name, indexed, indexed_bytes, files, size, last_sync))
    return out


# ---------------------------------------------------------------- tổng hợp
def scan_backup_dir(root: Path | str, *, check_sha256: bool = False) -> BackupScan:
    """Quét thư mục backup; không ném lỗi vì thư mục sai (kết quả kèm `warnings`)."""
    root = Path(root)
    if not root.is_dir():
        return BackupScan(root, False, warnings=("Thư mục không tồn tại hoặc không phải thư mục.",))
    warnings: list[str] = []
    snapshots = scan_db_snapshots(root, check_sha256=check_sha256)
    buckets = scan_mirror(root)
    scan = BackupScan(root, True, tuple(snapshots), tuple(buckets))
    if not scan.is_backup:
        warnings.append(
            "Không thấy snapshot CSDL hay gương S3 nào: đây không phải thư mục backup của co2.backup."
        )
    for s in snapshots:
        if s.problems:
            warnings.append(f"Snapshot {s.id}: " + "; ".join(s.problems))
    for b in buckets:
        if b.indexed_objects and not b.complete:
            warnings.append(
                f"Bucket {b.bucket}: chỉ mục có {b.indexed_objects} object nhưng gương trên đĩa chỉ có {b.disk_files}."
            )
    return BackupScan(root, True, tuple(snapshots), tuple(buckets), tuple(warnings))
