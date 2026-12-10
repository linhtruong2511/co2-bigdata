"""Tải tệp thô (RAW) lên/xuống S3 kèm so checksum SHA-256.

- RAW **bất biến** (nguyên tắc 4): :func:`upload_file` không ghi đè tệp khác nội dung.
- Checksum SHA-256 của nội dung được lưu kèm object (user metadata ``sha256`` của S3 API chuẩn),
  nên so được nội dung thật chứ không chỉ kích thước. ETag không dùng được vì khác nhau giữa
  upload một phần và nhiều phần.
- Tải xuống ghi vào tệp tạm cạnh đích rồi đổi tên (``os.replace``), nên đích không bao giờ ở
  trạng thái dở dang; sai checksum thì xóa tệp tạm và báo lỗi.
- Đường dẫn object có dạng ``<bucket>/<key>`` (lấy từ :mod:`co2.storage.paths`).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from co2.storage import paths
from co2.storage.s3 import get_filesystem

_BLOCK = 1 << 20  # 1 MiB
_META_KEY = "sha256"


class ChecksumMismatch(ValueError):
    """Nội dung không khớp checksum kỳ vọng."""


@dataclass(frozen=True)
class Transferred:
    """Kết quả chuyển tệp. `transferred` = False nếu không phải làm gì (đã có, cùng nội dung)."""

    size_bytes: int
    checksum: str
    transferred: bool = True


def file_sha256(path: str | Path) -> str:
    """SHA-256 (hex) của một tệp cục bộ, đọc theo khối."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(_BLOCK):
            h.update(block)
    return h.hexdigest()


def _remote_head(fs, path: str) -> dict | None:
    """Kích thước + checksum lưu kèm object; None nếu object chưa có."""
    bucket, key = paths.split_bucket(path)
    fs.invalidate_cache(path)
    if not fs.exists(path):
        return None
    head = fs.call_s3("head_object", Bucket=bucket, Key=key)
    return {"size": head["ContentLength"], "checksum": (head.get("Metadata") or {}).get(_META_KEY)}


def upload_file(
    local_path: str | Path,
    path: str,
    *,
    overwrite: bool = False,
    checksum: str | None = None,
    fs=None,
) -> Transferred:
    """Tải một tệp cục bộ lên ``path``.

    - Chưa có object → tải lên, kiểm tra kích thước phía S3 khớp.
    - Đã có cùng nội dung (cùng SHA-256) → không làm gì, ``transferred=False`` (gọi lại an toàn).
    - Đã có nội dung khác → ``FileExistsError`` (RAW không ghi đè), trừ khi ``overwrite=True``.

    ``checksum``: SHA-256 của tệp nếu người gọi đã tính (bỏ qua băm lại, tránh đọc tệp lần nữa);
    phải đúng, hàm không kiểm tra lại.
    """
    fs = fs or get_filesystem()
    local = Path(local_path)
    size = local.stat().st_size
    checksum = checksum or file_sha256(local)

    remote = _remote_head(fs, path)
    if remote is not None:
        if remote["size"] == size and remote["checksum"] == checksum:
            return Transferred(size, checksum, transferred=False)
        if not overwrite:
            raise FileExistsError(
                f"{path} đã có với nội dung khác (kích thước {remote['size']} so với {size}); "
                "RAW không ghi đè"
            )

    fs.put_file(str(local), path, Metadata={_META_KEY: checksum})
    fs.invalidate_cache(path)
    uploaded = fs.info(path)["size"]
    if uploaded != size:
        raise OSError(f"tải lên {path} lỗi: S3 báo {uploaded} byte, tệp gốc {size} byte")
    return Transferred(size, checksum)


class RawObjectMissing(FileNotFoundError):
    """Object RAW có trong danh mục nhưng không còn trên S3 (bị xóa/mất sau khi đăng ký)."""


def download_file(
    path: str, local_path: str | Path, *, expected_checksum: str | None = None, fs=None
) -> Transferred:
    """Tải ``path`` về ``local_path`` (tạo thư mục cha nếu cần), tính SHA-256 khi tải.

    Có ``expected_checksum`` mà không khớp → ``ChecksumMismatch``, không để lại tệp nào.
    Object không tồn tại → ``RawObjectMissing`` (là một ``FileNotFoundError``).
    """
    fs = fs or get_filesystem()
    dest = Path(local_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fs.invalidate_cache(path)
    if not fs.exists(path):
        raise RawObjectMissing(path)

    h = hashlib.sha256()
    size = 0
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=dest.name + ".", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out, fs.open(path, "rb") as src:
            while block := src.read(_BLOCK):
                out.write(block)
                h.update(block)
                size += len(block)
        digest = h.hexdigest()
        if expected_checksum is not None and digest != expected_checksum:
            raise ChecksumMismatch(
                f"{path}: checksum {digest[:12]}… khác kỳ vọng {expected_checksum[:12]}…"
            )
        os.replace(tmp_name, dest)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.remove(tmp_name)
        raise
    return Transferred(size, digest)
