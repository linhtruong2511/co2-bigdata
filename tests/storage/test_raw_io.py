"""Test tải RAW lên/xuống S3 thật (bucket tmp). Cần `docker compose up -d` trong deploy/."""

from __future__ import annotations

import hashlib
import os
import uuid

import pytest

from co2.storage import get_filesystem
from co2.storage.raw_io import ChecksumMismatch, download_file, file_sha256, upload_file

pytestmark = pytest.mark.integration


@pytest.fixture
def key():
    path = f"tmp/test_raw_io/{uuid.uuid4().hex}/x.nc4"
    yield path
    fs = get_filesystem()
    fs.invalidate_cache()
    if fs.exists(path):
        fs.rm(path)


def _write(tmp_path, data: bytes, name="src.bin"):
    p = tmp_path / name
    p.write_bytes(data)
    return p


def test_sha256_matches_hashlib(tmp_path):
    data = os.urandom(3 * (1 << 20) + 17)  # nhiều hơn một khối đọc
    assert file_sha256(_write(tmp_path, data)) == hashlib.sha256(data).hexdigest()


def test_upload_then_download_roundtrip(tmp_path, key):
    data = os.urandom(200_000)
    src = _write(tmp_path, data)
    up = upload_file(src, key)
    assert up.transferred and up.size_bytes == len(data)
    assert up.checksum == hashlib.sha256(data).hexdigest()

    out = tmp_path / "sub" / "dir" / "out.bin"
    down = download_file(key, out, expected_checksum=up.checksum)
    assert out.read_bytes() == data
    assert down.checksum == up.checksum and down.size_bytes == len(data)


def test_upload_same_content_twice_is_noop(tmp_path, key):
    src = _write(tmp_path, b"abc" * 1000)
    assert upload_file(src, key).transferred
    again = upload_file(src, key)
    assert not again.transferred and again.checksum == file_sha256(src)


def test_upload_different_content_refuses_to_overwrite(tmp_path, key):
    upload_file(_write(tmp_path, b"original"), key)
    with pytest.raises(FileExistsError):
        upload_file(_write(tmp_path, b"changed!!", "other.bin"), key)
    # cùng kích thước, khác nội dung: vẫn phát hiện nhờ SHA-256 (không chỉ so kích thước)
    with pytest.raises(FileExistsError):
        upload_file(_write(tmp_path, b"ORIGINAL", "same_size.bin"), key)
    down = download_file(key, tmp_path / "out.bin")
    assert (tmp_path / "out.bin").read_bytes() == b"original" and down.size_bytes == 8


def test_upload_overwrite_true_replaces(tmp_path, key):
    upload_file(_write(tmp_path, b"v1"), key)
    upload_file(_write(tmp_path, b"v2", "b.bin"), key, overwrite=True)
    download_file(key, tmp_path / "out.bin")
    assert (tmp_path / "out.bin").read_bytes() == b"v2"


def test_download_checksum_mismatch_leaves_no_files(tmp_path, key):
    upload_file(_write(tmp_path, b"data"), key)
    out = tmp_path / "dl" / "out.bin"
    with pytest.raises(ChecksumMismatch):
        download_file(key, out, expected_checksum="0" * 64)
    assert not out.exists()
    assert list(out.parent.iterdir()) == []  # tệp tạm .part cũng đã bị xóa


def test_download_failure_does_not_clobber_existing_destination(tmp_path, key):
    upload_file(_write(tmp_path, b"data"), key)
    out = _write(tmp_path, b"old good content", "keep.bin")
    with pytest.raises(ChecksumMismatch):
        download_file(key, out, expected_checksum="0" * 64)
    assert out.read_bytes() == b"old good content"


def test_download_missing_object(tmp_path):
    with pytest.raises(FileNotFoundError):
        download_file("tmp/test_raw_io/khong_co.nc4", tmp_path / "x.bin")
    assert list(tmp_path.iterdir()) == []


def test_multipart_upload_keeps_checksum(tmp_path, key):
    """Tệp lớn hơn khối nhiều phần của s3fs (50 MiB): metadata và nội dung vẫn đúng."""
    data = os.urandom(52 * (1 << 20))
    src = _write(tmp_path, data)
    up = upload_file(src, key)
    assert not upload_file(src, key).transferred  # lần hai nhận ra đã có, cùng SHA-256
    down = download_file(key, tmp_path / "big.out", expected_checksum=up.checksum)
    assert down.size_bytes == len(data)
