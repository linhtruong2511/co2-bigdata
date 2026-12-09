"""Fixture test gói co2.backup: gương S3 trên filesystem bộ nhớ, thư mục backup tạm."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fsspec.implementations.memory import MemoryFileSystem

from co2.backup.config import BackupSettings
from co2.backup.layout import Layout
from co2.backup.status import StatusWriter


class EtagMemoryFS(MemoryFileSystem):
    """Filesystem bộ nhớ có thêm ETag = MD5 nội dung (như S3 với object tải một phần)."""

    def find(self, path, maxdepth=None, withdirs=False, detail=False, **kwargs):
        found = super().find(path, maxdepth, withdirs, detail=True, **kwargs)
        for p, info in found.items():
            if info["type"] == "file":
                info["ETag"] = f'"{hashlib.md5(self.cat_file(p)).hexdigest()}"'
        return found if detail else list(found)


@pytest.fixture
def mem_fs():
    """Kho S3 giả: ``fs.pipe("/raw/a.nc", b"...")`` tạo object (bucket = thư mục đầu)."""
    MemoryFileSystem.store.clear()
    MemoryFileSystem.pseudo_dirs[:] = [""]
    fs = EtagMemoryFS(skip_instance_cache=True)
    yield fs
    MemoryFileSystem.store.clear()
    MemoryFileSystem.pseudo_dirs[:] = [""]


@pytest.fixture
def settings(tmp_path) -> BackupSettings:
    return BackupSettings(root=tmp_path / "backups", keep=2, buckets=("raw", "products"), workers=4)


@pytest.fixture
def layout(settings) -> Layout:
    lay = Layout(settings.root)
    lay.ensure()
    return lay


@pytest.fixture
def status(layout) -> StatusWriter:
    return StatusWriter(layout, "files", "20260101T000000Z", min_interval=0)


def put(fs, bucket: str, key: str, data: bytes) -> None:
    fs.pipe(f"/{bucket}/{key}", data)


def mirror_bytes(layout: Layout, bucket: str, key: str) -> bytes:
    return (Path(layout.mirror(bucket)) / key).read_bytes()
