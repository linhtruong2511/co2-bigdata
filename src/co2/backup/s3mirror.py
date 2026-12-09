"""Đồng bộ **tăng dần** giữa bucket S3 và thư mục gương cục bộ, cả hai chiều.

Chỉ dùng giao diện `fsspec` (`find(detail=True)`, `get_file`, `put_file`), nên chạy với `s3fs` thật lẫn
filesystem giả trong test. Mỗi bucket có một **chỉ mục** `files/index/<bucket>.jsonl` (key, size, etag của
lần đồng bộ gần nhất): object chỉ được chép khi chưa có trong chỉ mục, size/ETag đã đổi, hoặc tệp gương
thiếu/sai kích thước.

Chép qua tệp tạm `*.co2-partial` rồi `os.replace`, nên gương không bao giờ chứa tệp nửa chừng. Mặc định
**không xóa** tệp trong gương khi object đã biến mất ở nguồn (`prune=True` mới xóa).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from co2.backup.errors import BackupError
from co2.backup.layout import Layout

log = logging.getLogger(__name__)

PARTIAL_SUFFIX = ".co2-partial"
CHECKPOINT_EVERY = 1000  # ghi lại chỉ mục sau mỗi N object để lần chạy bị ngắt không phải chép lại
MAX_SAMPLES = 20
_MD5_RE = re.compile(r"^[0-9a-f]{32}$")

Progress = Callable[[int, int], None]  # (byte đã xong, tổng byte cần chép)


@dataclass(frozen=True)
class ObjInfo:
    size: int
    etag: str | None = None


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _same(known: ObjInfo | None, remote: ObjInfo) -> bool:
    """`known` (chỉ mục) khớp `remote` không. ETag chỉ so khi cả hai bên có."""
    if known is None or known.size != remote.size:
        return False
    return known.etag is None or remote.etag is None or known.etag == remote.etag


# ---------------------------------------------------------------- đường dẫn / chỉ mục
def local_path(root: Path, key: str) -> Path:
    """Đường dẫn gương của một key S3. Từ chối key có thể thoát khỏi thư mục gương (`..`, tuyệt đối...)."""
    parts = key.split("/")
    if (
        not key
        or key.startswith("/")
        or "\\" in key
        or "\x00" in key
        or any(p in ("", ".", "..") for p in parts)
    ):
        raise BackupError(f"Khóa object không an toàn, bỏ qua: {key!r}")
    return root.joinpath(*parts)


def read_index(path: Path) -> dict[str, ObjInfo]:
    out: dict[str, ObjInfo] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
            out[d["key"]] = ObjInfo(int(d["size"]), d.get("etag"))
        except (ValueError, KeyError, TypeError):
            continue  # dòng hỏng (ghi dở): bỏ qua, object đó sẽ được chép lại
    return out


def write_index(path: Path, index: dict[str, ObjInfo]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for key in sorted(index):
            info = index[key]
            f.write(
                json.dumps({"key": key, "size": info.size, "etag": info.etag}, ensure_ascii=False)
                + "\n"
            )
    os.replace(tmp, path)


def _scan_dir(path: str) -> tuple[list[tuple[str, int]], list[str]]:
    """Một thư mục: (các tệp kèm kích thước, các thư mục con). Tệp biến mất giữa chừng thì bỏ qua."""
    files: list[tuple[str, int]] = []
    dirs: list[str] = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        dirs.append(entry.path)
                    else:
                        files.append((entry.path, entry.stat().st_size))
                except OSError:
                    continue
    except OSError:
        pass
    return files, dirs


def scan_files(root: Path, workers: int = 8) -> list[tuple[str, int]]:
    """Mọi tệp dưới `root` kèm kích thước, duyệt **song song từng tầng thư mục**.

    Lý do: gương thường nằm trên bind-mount (Docker Desktop/Windows qua 9p) nơi mỗi lần đọc thư mục tốn
    ~13 ms; Zarr sinh một thư mục cho mỗi mức chunk (1 497 thư mục cho 923 tệp) nên `os.walk` tuần tự
    mất ~19 giây, còn đọc song song 8 luồng chỉ vài giây."""
    out: list[tuple[str, int]] = []
    level = [str(root)]
    with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="backup-scan") as pool:
        while level:
            nxt: list[str] = []
            for files, dirs in pool.map(_scan_dir, level):
                out.extend(files)
                nxt.extend(dirs)
            level = nxt
    return out


def local_files(root: Path, workers: int = 8) -> dict[str, int]:
    """key -> size của mọi tệp trong gương (bỏ tệp tạm của ta)."""
    if not root.is_dir():
        return {}
    out: dict[str, int] = {}
    for path, size in scan_files(root, workers):
        if path.endswith(PARTIAL_SUFFIX):
            continue
        out[Path(path).relative_to(root).as_posix()] = size
    return out


def _remove_partials(root: Path, workers: int = 8) -> None:
    if not root.is_dir():
        return
    for path, _size in scan_files(root, workers):
        if path.endswith(PARTIAL_SUFFIX):
            with contextlib.suppress(OSError):
                Path(path).unlink()


# ---------------------------------------------------------------- liệt kê nguồn
def _etag(info: dict[str, Any]) -> str | None:
    raw = info.get("ETag") or info.get("etag")
    return str(raw).strip('"') if raw else None


def list_bucket(fs: Any, bucket: str) -> dict[str, ObjInfo]:
    try:
        found = fs.find(bucket, detail=True)
    except FileNotFoundError:
        raise BackupError(f"Bucket '{bucket}' không tồn tại") from None
    except Exception as exc:
        raise BackupError(f"Không liệt kê được bucket '{bucket}': {type(exc).__name__}") from exc
    prefix = f"{bucket}/"
    out: dict[str, ObjInfo] = {}
    for path, info in found.items():
        if info.get("type") not in (None, "file"):
            continue
        path = path.lstrip("/")  # s3fs trả "bucket/key"; filesystem bộ nhớ (test) trả "/bucket/key"
        if not path.startswith(prefix):
            log.warning("Bỏ qua đường dẫn ngoài bucket %s: %r", bucket, path)
            continue
        key = path[len(prefix) :]
        if not key or key.endswith("/"):  # nhãn "thư mục" của S3
            continue
        out[key] = ObjInfo(int(info.get("size") or 0), _etag(info))
    return out


# ---------------------------------------------------------------- kế hoạch + thực thi (S3 -> gương)
@dataclass
class BucketPlan:
    bucket: str
    remote: dict[str, ObjInfo]
    index: dict[str, ObjInfo]
    to_copy: list[str]
    skipped: int
    to_prune: list[str]
    errors: list[str] = field(default_factory=list)

    @property
    def bytes_to_copy(self) -> int:
        return sum(self.remote[k].size for k in self.to_copy)

    @property
    def bytes_total(self) -> int:
        return sum(o.size for o in self.remote.values())


def plan_bucket(
    fs: Any, bucket: str, layout: Layout, *, prune: bool = False, workers: int = 8
) -> BucketPlan:
    """Liệt kê bucket, so với chỉ mục và gương để biết object nào cần chép. Chưa ghi gì."""
    remote = list_bucket(fs, bucket)
    index = read_index(layout.index_file(bucket))
    dest = layout.mirror(bucket)
    on_disk = local_files(dest, workers)
    to_copy: list[str] = []
    errors: list[str] = []
    skipped = 0
    for key, info in remote.items():
        try:
            local_path(dest, key)
        except BackupError as exc:
            errors.append(str(exc))
            continue
        if _same(index.get(key), info) and on_disk.get(key) == info.size:
            skipped += 1
        else:
            to_copy.append(key)
    to_prune = sorted(k for k in on_disk if k not in remote) if prune else []
    return BucketPlan(bucket, remote, index, sorted(to_copy), skipped, to_prune, errors)


@dataclass
class BucketResult:
    bucket: str
    listed: int = 0
    copied: int = 0
    skipped: int = 0
    pruned: int = 0
    bytes_copied: int = 0
    bytes_total: int = 0
    error_count: int = 0
    error_samples: list[str] = field(default_factory=list)

    def error(self, message: str) -> None:
        self.error_count += 1
        if len(self.error_samples) < MAX_SAMPLES:
            self.error_samples.append(message)

    def as_dict(self) -> dict[str, Any]:
        return {
            "bucket": self.bucket,
            "listed": self.listed,
            "copied": self.copied,
            "skipped": self.skipped,
            "pruned": self.pruned,
            "bytes_copied": self.bytes_copied,
            "bytes_total": self.bytes_total,
            "errors": self.error_count,
            "error_samples": self.error_samples,
        }


def _copy_one(fs: Any, bucket: str, key: str, info: ObjInfo, dest: Path) -> None:
    target = local_path(dest, key)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + PARTIAL_SUFFIX)
    try:
        fs.get_file(f"{bucket}/{key}", str(tmp))
        got = tmp.stat().st_size
        if got != info.size:
            raise BackupError(f"{key}: tải về {got} byte, nguồn báo {info.size} byte")
        os.replace(tmp, target)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def execute_plan(
    fs: Any,
    plan: BucketPlan,
    layout: Layout,
    *,
    workers: int = 8,
    progress: Callable[[int], None] | None = None,
) -> BucketResult:
    """Chép các object trong `plan.to_copy`, ghi chỉ mục (kể cả khi bị ngắt giữa chừng).

    Lỗi từng object được đếm và đi tiếp (chúng sẽ được chép lại ở lần sau); `progress(bytes)` được gọi
    sau mỗi object xong với số byte của object đó."""
    dest = layout.mirror(plan.bucket)
    dest.mkdir(parents=True, exist_ok=True)
    _remove_partials(dest, workers)
    res = BucketResult(
        plan.bucket,
        listed=len(plan.remote),
        skipped=plan.skipped,
        bytes_total=plan.bytes_total,
    )
    for msg in plan.errors:
        res.error(msg)

    # Chỉ mục mới: giữ mục cũ (kể cả object đã biến mất ở nguồn, để `verify` còn kiểm được), mục của object
    # cần chép được cập nhật khi chép xong.
    index = dict(plan.index)

    index_path = layout.index_file(plan.bucket)
    lock = threading.Lock()
    since_checkpoint = 0
    interrupted = False

    def work(key: str) -> tuple[str, ObjInfo | None, str | None]:
        info = plan.remote[key]
        try:
            _copy_one(fs, plan.bucket, key, info, dest)
        except Exception as exc:  # noqa: BLE001 - lỗi một object không được làm dừng cả lượt
            return key, None, f"{key}: {type(exc).__name__}: {exc}"
        return key, info, None

    def absorb(key: str, info: ObjInfo | None, err: str | None) -> None:
        nonlocal since_checkpoint
        with lock:
            if err is not None:
                res.error(err)
                return
            assert info is not None
            index[key] = info
            res.copied += 1
            res.bytes_copied += info.size
            since_checkpoint += 1
            if since_checkpoint >= CHECKPOINT_EVERY:
                write_index(index_path, index)
                since_checkpoint = 0
        if progress:
            progress(info.size)

    n_workers = max(1, workers)
    pool = ThreadPoolExecutor(max_workers=n_workers, thread_name_prefix="backup-s3")
    pending: set = set()
    try:
        # Giữ tối đa `4 × workers` việc đang chờ thay vì nạp cả trăm nghìn future một lúc.
        for key in plan.to_copy:
            pending.add(pool.submit(work, key))
            if len(pending) >= n_workers * 4:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for f in done:
                    absorb(*f.result())
        for f in pending:
            absorb(*f.result())
    except BaseException:
        interrupted = True
        pool.shutdown(wait=False, cancel_futures=True)
        # Ghi nhận các object đã chép xong nhưng chưa kịp vào chỉ mục (lần sau khỏi chép lại).
        for f in pending:
            if f.done() and not f.cancelled() and f.exception() is None:
                absorb(*f.result())
        raise
    finally:
        if not interrupted:
            pool.shutdown(wait=True)
        # Lưu tiến độ dù có bị ngắt: lần sau chỉ chép phần còn thiếu. Luồng chép có thể còn chạy (khi bị
        # ngắt) nên chụp bản sao dưới khóa.
        with lock:
            snapshot = dict(index)
        write_index(index_path, snapshot)

    for key in plan.to_prune:
        try:
            local_path(dest, key).unlink()
            index.pop(key, None)
            res.pruned += 1
        except (OSError, BackupError) as exc:
            res.error(f"prune {key}: {exc}")
    if plan.to_prune:
        write_index(index_path, index)
        _remove_empty_dirs(dest)
    return res


def _remove_empty_dirs(root: Path) -> None:
    for dirpath, _dirs, _files in os.walk(root, topdown=False):
        if Path(dirpath) != root:
            with contextlib.suppress(OSError):  # rmdir từ chối thư mục còn nội dung
                os.rmdir(dirpath)


def check_free_space(dest: Path, need_bytes: int, *, margin: float = 1.1) -> None:
    """Dừng sớm (trước khi chép) nếu thư mục đích không đủ chỗ cho phần cần chép thêm."""
    dest.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(dest).free
    if need_bytes * margin > free:
        raise BackupError(
            f"Không đủ dung lượng trống: cần ~{human_bytes(need_bytes * margin)} "
            f"(gồm dự phòng {int((margin - 1) * 100)}%), còn {human_bytes(free)} tại {dest}"
        )


# ---------------------------------------------------------------- gương -> S3 (khôi phục)
def restore_bucket(
    fs: Any,
    bucket: str,
    layout: Layout,
    *,
    overwrite: bool = False,
    workers: int = 8,
    progress: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """Chép gương ngược lên bucket (bucket phải tồn tại, tạo bằng `s3-init`).

    Mặc định chỉ chép object **còn thiếu** trong bucket: object đang có (kể cả khác kích thước) được giữ
    vì có thể mới hơn bản backup. `overwrite=True` ghi đè mọi object khác kích thước."""
    try:
        exists = fs.exists(bucket)
    except Exception as exc:
        raise BackupError(f"Không truy cập được S3: {type(exc).__name__}") from exc
    if not exists:
        raise BackupError(
            f"Bucket '{bucket}' chưa tồn tại: tạo bucket (deploy s3-init) rồi chạy lại"
        )
    mirror = layout.mirror(bucket)
    on_disk = local_files(mirror, workers)
    if not on_disk:
        raise BackupError(f"Gương của bucket '{bucket}' trống: chưa có gì để khôi phục")
    remote = list_bucket(fs, bucket)

    to_put: list[str] = []
    kept_different = 0
    for key, size in on_disk.items():
        cur = remote.get(key)
        if cur is None:
            to_put.append(key)
        elif cur.size != size:
            if overwrite:
                to_put.append(key)
            else:
                kept_different += 1
    to_put.sort()

    res = BucketResult(bucket, listed=len(on_disk), skipped=len(on_disk) - len(to_put))
    lock = threading.Lock()

    def put(key: str) -> tuple[str, int, str | None]:
        try:
            fs.put_file(str(local_path(mirror, key)), f"{bucket}/{key}")
        except Exception as exc:  # noqa: BLE001 - lỗi một object không được làm dừng cả lượt
            return key, 0, f"{key}: {type(exc).__name__}: {exc}"
        return key, on_disk[key], None

    with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="backup-s3") as pool:
        for key, size, err in pool.map(put, to_put):
            with lock:
                if err:
                    res.error(err)
                else:
                    res.copied += 1
                    res.bytes_copied += size
            if progress and not err:
                progress(size)
    out = res.as_dict()
    out["kept_different"] = kept_different
    return out


# ---------------------------------------------------------------- kiểm tra gương
def _md5(path: Path) -> str:
    h = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def _sample(keys: Iterable[str]) -> list[str]:
    out = []
    for k in keys:
        out.append(k)
        if len(out) >= MAX_SAMPLES:
            break
    return out


def verify_bucket(
    fs: Any, bucket: str, layout: Layout, *, deep: bool = False, workers: int = 8
) -> dict[str, Any]:
    """So gương với chỉ mục và với bucket thật.

    - **lost**: có trong chỉ mục nhưng tệp gương mất → hỏng.
    - **corrupt**: tệp gương sai kích thước (hoặc, khi `deep`, sai MD5 so với ETag) → hỏng.
    - not_backed_up / changed / deleted_at_source: nguồn đã thay đổi sau lần backup (chỉ báo, không hỏng).
    """
    index = read_index(layout.index_file(bucket))
    on_disk = local_files(layout.mirror(bucket), workers)
    remote = list_bucket(fs, bucket)
    mirror = layout.mirror(bucket)

    lost = sorted(k for k in index if k not in on_disk)
    corrupt = sorted(k for k, info in index.items() if k in on_disk and on_disk[k] != info.size)
    deep_checked = 0
    if deep:
        candidates = [
            k
            for k, info in index.items()
            if k in on_disk and k not in corrupt and info.etag and _MD5_RE.fullmatch(info.etag)
        ]

        def hash_one(key: str) -> tuple[str, bool]:
            return key, _md5(local_path(mirror, key)) == index[key].etag

        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for key, good in pool.map(hash_one, candidates):
                deep_checked += 1
                if not good:
                    corrupt.append(key)
        corrupt.sort()
    not_backed_up = sorted(k for k in remote if k not in index)
    changed = sorted(k for k, r in remote.items() if k in index and not _same(index[k], r))
    deleted = sorted(k for k in index if k not in remote)
    return {
        "bucket": bucket,
        "ok": not lost and not corrupt,
        "up_to_date": not not_backed_up and not changed,
        "objects_in_index": len(index),
        "objects_in_bucket": len(remote),
        "deep": deep,
        "deep_checked": deep_checked,
        "lost": len(lost),
        "corrupt": len(corrupt),
        "not_backed_up": len(not_backed_up),
        "changed": len(changed),
        "deleted_at_source": len(deleted),
        "samples": {
            "lost": _sample(lost),
            "corrupt": _sample(corrupt),
            "not_backed_up": _sample(not_backed_up),
            "changed": _sample(changed),
            "deleted_at_source": _sample(deleted),
        },
    }
